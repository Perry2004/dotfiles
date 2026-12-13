import type {
  AssistantImages,
  Credential,
  ProviderImages,
} from "@earendil-works/pi-ai";
import {
  type ExtensionAPI,
  getAgentDir,
  type ProviderModelConfig,
  readStoredCredential,
} from "@earendil-works/pi-coding-agent";
import { randomUUID } from "node:crypto";
import { mkdir, readFile, rename, rm, writeFile } from "node:fs/promises";
import { join } from "node:path";

// ============================================================================
// Global Configuration
// ============================================================================

const CONFIG = {
  files: {
    models: "models.json",
    settings: "settings.json",
    cacheDir: join(getAgentDir(), "cache"),
  },
  proxy: {
    defaultApi: "openai-responses",
    discoveryTimeoutMs: 5_000,
    modelsPath: "/models",
    openaiImagesPath: "/images/generations",
    geminiImagesPath: (id: string) => `/v1beta/models/${id}:generateContent`,
  },
  defaults: {
    // The proxy advertises IDs without prices; billing stays with the proxy.
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    contextWindow: 500_000,
    input: ["text", "image"] as ("text" | "image")[],
    thinkingLevelMap: { minimal: null, xhigh: "xhigh" } as const,
  },
} as const;

interface ChatFamilySpec {
  match: RegExp;
  exclude?: RegExp;
  contextWindow?: number;
  maxTokens: number;
  reasoning: boolean | ((id: string) => boolean);
  input?: ("text" | "image")[];
}

const CATALOG = {
  chat: {
    codex: {
      match: /^gpt-\d/,
      maxTokens: 128_000,
      reasoning: true,
    },
    gemini: {
      // Allow base families only. The global list also includes router models,
      // autocomplete, orchestrators, image IDs and fixed thinking variants.
      match: /^gemini-\d+(?:\.\d+)?-(?:[a-z]+|flash-lite)$/,
      exclude:
        /-(?:image|embedding|preview|thinking|tiered|orchestrator|low|medium|high|xhigh)$/,
      maxTokens: 65_536,
      reasoning: (id: string) => !id.startsWith("gemini-2."),
    },
    claude: {
      match: /^claude-(opus|sonnet|haiku)-/,
      exclude: /^claude-(?:opus|sonnet)-5-5-(?:low|medium|high)$/,
      maxTokens: 65_536,
      reasoning: false,
    },
  } satisfies Record<string, ChatFamilySpec>,
  image: {
    // Prefer the highest numeric version; unsuffixed release beats variants.
    latestGptImageMatch: /^gpt-image-\d/,
    // CPA's OpenAI Images endpoint rejects Nano Banana, so these use Gemini's
    // native generateContent endpoint on the same proxy.
    geminiNativeIds: new Set<string>(["gemini-nano-banana-3"]),
  },
};

// ============================================================================
// Proxy Config & Model Catalog
// ============================================================================

interface ProxyConfig {
  provider: string;
  baseUrl: string;
  api: string;
  imageApi: string;
  cache: string;
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

async function readConfig(file: string): Promise<Record<string, unknown>> {
  try {
    const value: unknown = JSON.parse(
      await readFile(join(getAgentDir(), file), "utf8"),
    );
    return isObject(value) ? value : {};
  } catch {
    return {};
  }
}

async function loadProxy(): Promise<ProxyConfig | undefined> {
  const [{ providers }, { defaultProvider }] = await Promise.all([
    readConfig(CONFIG.files.models),
    readConfig(CONFIG.files.settings),
  ]);
  if (!isObject(providers)) return;

  let fallback: ProxyConfig | undefined;
  for (const [provider, entry] of Object.entries(providers)) {
    if (!provider.trim() || !isObject(entry)) continue;
    if (typeof entry.baseUrl !== "string") continue;
    const baseUrl = entry.baseUrl.trim().replace(/\/+$/, "");
    if (!/^https?:\/\//i.test(baseUrl) || !URL.canParse(baseUrl)) continue;
    const safeProvider = encodeURIComponent(provider.toWellFormed());
    const config: ProxyConfig = {
      provider,
      baseUrl,
      api:
        (typeof entry.api === "string" && entry.api.trim()) ||
        CONFIG.proxy.defaultApi,
      imageApi: `${provider}-images`,
      cache: join(CONFIG.files.cacheDir, `${safeProvider}.json`),
    };
    if (provider === defaultProvider) return config;
    fallback ??= config;
  }
  return fallback;
}

function matchChatFamily(id: string): ChatFamilySpec | undefined {
  for (const family of Object.values<ChatFamilySpec>(CATALOG.chat)) {
    if (family.match.test(id) && !family.exclude?.test(id)) return family;
  }
  return undefined;
}

function buildCatalog(ids: string[], imageApi: string): ProviderModelConfig[] {
  const models: ProviderModelConfig[] = [];
  const unique = [...new Set(ids)].sort();
  const latestGptImage = unique
    .filter((id) => CATALOG.image.latestGptImageMatch.test(id))
    .sort((a, b) => {
      const version = (id: string) => id.split("-")[2] ?? "";
      return version(b).localeCompare(version(a), "en", { numeric: true });
    })[0];

  for (const id of unique) {
    if (id === latestGptImage || CATALOG.image.geminiNativeIds.has(id)) {
      models.push({
        type: "image",
        id,
        name: id,
        api: imageApi,
        input: ["text"],
        output: ["image"],
        cost: CONFIG.defaults.cost,
      });
      continue;
    }

    const family = matchChatFamily(id);
    if (!family) continue;

    const reasoning =
      typeof family.reasoning === "function"
        ? family.reasoning(id)
        : family.reasoning;
    models.push({
      type: "chat",
      id,
      name: id,
      cost: CONFIG.defaults.cost,
      reasoning,
      ...(reasoning && { thinkingLevelMap: CONFIG.defaults.thinkingLevelMap }),
      input: family.input ?? CONFIG.defaults.input,
      contextWindow: family.contextWindow ?? CONFIG.defaults.contextWindow,
      maxTokens: family.maxTokens,
    });
  }
  return models;
}

async function snapshot(cache: string, ids: string[]) {
  const tmp = `${cache}.${randomUUID()}`;
  try {
    await mkdir(CONFIG.files.cacheDir, { recursive: true });
    await writeFile(tmp, JSON.stringify(ids), { mode: 0o600 });
    await rename(tmp, cache);
  } finally {
    await rm(tmp, { force: true });
  }
}

async function discover(
  { baseUrl, cache, imageApi }: ProxyConfig,
  credential?: Credential,
  signal?: AbortSignal,
): Promise<ProviderModelConfig[]> {
  signal?.throwIfAborted();
  if (credential?.type === "api_key" && credential.key) {
    try {
      const timeout = AbortSignal.timeout(CONFIG.proxy.discoveryTimeoutMs);
      const res = await fetch(`${baseUrl}${CONFIG.proxy.modelsPath}`, {
        headers: { Authorization: `Bearer ${credential.key}` },
        signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
        redirect: "error",
      });
      if (res.ok) {
        const { data } = (await res.json()) as { data: { id: string }[] };
        const models = buildCatalog(
          data.map((m) => m.id).filter((id) => typeof id === "string"),
          imageApi,
        );
        if (models.length) {
          signal?.throwIfAborted();
          // Cache only public model IDs. A read-only cache must not block startup.
          await snapshot(
            cache,
            models.map((m) => m.id),
          ).catch(() => undefined);
          return models;
        }
      }
    } catch {
      signal?.throwIfAborted();
    }
  }
  try {
    const ids: unknown = JSON.parse(await readFile(cache, "utf8"));
    if (Array.isArray(ids) && ids.every((id) => typeof id === "string"))
      return buildCatalog(ids, imageApi);
  } catch {
    // No usable snapshot on first launch.
  }
  return [];
}

// ============================================================================
// Image Generation Adapter
// ============================================================================

function imageRequest(
  baseUrl: string,
  id: string,
  prompt: string,
  aspectRatio?: string,
) {
  if (CATALOG.image.geminiNativeIds.has(id)) {
    return {
      url: new URL(CONFIG.proxy.geminiImagesPath(id), baseUrl),
      payload: {
        contents: [{ role: "user", parts: [{ text: prompt }] }],
        generationConfig: {
          responseModalities: ["TEXT", "IMAGE"],
          ...(aspectRatio && { imageConfig: { aspectRatio } }),
        },
      },
    };
  }
  return {
    url: `${baseUrl}${CONFIG.proxy.openaiImagesPath}`,
    payload: { model: id, prompt, response_format: "b64_json" },
  };
}

interface ImageResponse {
  data?: { b64_json?: string }[];
  candidates?: { content?: { parts?: { inlineData?: { data: string } }[] } }[];
}

function decodeImages(body: ImageResponse) {
  const encoded =
    body.data?.map((item) => item.b64_json) ??
    body.candidates?.flatMap(
      (c) => c.content?.parts?.map((p) => p.inlineData?.data) ?? [],
    ) ??
    [];
  return encoded.flatMap((data) => {
    if (!data) return [];
    const bytes = Buffer.from(data.slice(0, 16), "base64");
    let mimeType: string;
    if (bytes[0] === 0x89 && bytes.toString("ascii", 1, 4) === "PNG")
      mimeType = "image/png";
    else if (bytes[0] === 0xff && bytes[1] === 0xd8) mimeType = "image/jpeg";
    else if (bytes.toString("ascii", 8, 12) === "WEBP") mimeType = "image/webp";
    else return [];
    return [{ type: "image" as const, data, mimeType }];
  });
}

const imageProvider = (baseUrl: string): ProviderImages => ({
  async generateImages(model, context, options) {
    const result = {
      api: model.api,
      provider: model.provider,
      model: model.id,
      timestamp: Date.now(),
    };
    const failure = (errorMessage: string): AssistantImages => ({
      ...result,
      output: [],
      errorMessage,
      stopReason: options?.signal?.aborted ? "aborted" : "error",
    });
    if (!options?.apiKey)
      return failure(`Missing ${model.provider} credentials`);
    const prompt = context.input
      .map((part) => (part.type === "text" ? part.text : ""))
      .join("\n")
      .trim();
    if (!prompt || context.input.some((part) => part.type !== "text"))
      return failure("Expected a text-only image prompt");
    try {
      const { url, payload } = imageRequest(
        (model.baseUrl ?? baseUrl).replace(/\/+$/, ""),
        model.id,
        prompt,
        options.aspectRatio,
      );
      const body = (await options.onPayload?.(payload, model)) ?? payload;
      const response = await (options.fetch ?? fetch)(url, {
        method: "POST",
        redirect: "error",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${options.apiKey}`,
        },
        body: JSON.stringify(body),
        signal: options.signal,
      });
      await options.onResponse?.(
        {
          status: response.status,
          headers: Object.fromEntries(response.headers),
        },
        model,
      );
      if (!response.ok)
        return failure(`Image generation returned HTTP ${response.status}`);
      const output = decodeImages((await response.json()) as ImageResponse);
      if (!output.length)
        return failure("Expected inline PNG, JPEG or WebP data");
      return { ...result, output, stopReason: "stop" };
    } catch {
      // Never surface raw response bodies or request credentials.
      return failure("Image request failed");
    }
  },
});

// ============================================================================
// Extension Entrypoint
// ============================================================================

export default async function (pi: ExtensionAPI) {
  const config = await loadProxy();
  if (!config) return;
  const { provider, baseUrl, api, imageApi } = config;
  const models = await discover(config, readStoredCredential(provider));
  pi.registerProvider(provider, {
    baseUrl,
    api,
    models,
    images: { [imageApi]: imageProvider(baseUrl) },
    async refreshModels({ allowNetwork, credential, signal }) {
      const refreshed = await discover(
        config,
        allowNetwork ? credential : undefined,
        signal,
      );
      signal.throwIfAborted();
      return refreshed.length ? refreshed : models;
    },
  });

  // Offer hosted search to GPT chat models through the proxy's Responses API.
  if (provider !== "llm-proxy" || api !== "openai-responses") return;
  pi.on("before_provider_request", ({ payload }, { model }) => {
    if (
      model?.provider !== provider ||
      model.api !== api ||
      matchChatFamily(model.id) !== CATALOG.chat.codex ||
      !isObject(payload) ||
      payload.model !== model.id ||
      !Array.isArray(payload.input)
    )
      return;

    // Don't enable tools or broaden a caller's restricted tool choice.
    const { tools, tool_choice } = payload;
    if (
      !Array.isArray(tools) ||
      !tools.length ||
      payload.max_tool_calls === 0 ||
      (tool_choice !== undefined && tool_choice !== "auto") ||
      tools.some(
        (tool) =>
          typeof tool?.type !== "string" || /^web_search(?:_|$)/.test(tool.type),
      )
    )
      return;

    return {
      ...payload,
      tools: [...tools, { type: "web_search", external_web_access: true }],
    };
  });
}
