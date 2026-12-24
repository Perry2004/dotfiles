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
import { readFile } from "node:fs/promises";
import { join } from "node:path";

const PROVIDER = "llm-proxy";
const IMAGE_API = `${PROVIDER}-images`;
const OPENCODE_GO_MODELS_URL =
  "https://opencode.ai/inference/go/openai/v1/models";
const OPENCODE_PREFIX = "oc/";
// Billing stays with the proxy.
const COST = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 };
const GPT_CHAT = /^gpt-\d/;
// Nano Banana requires the native generateContent endpoint on the same proxy.
const GEMINI_IMAGE = "gemini-nano-banana-3";

interface OpenCodeModelMeta {
  id?: unknown;
  type?: unknown;
  modalities?: { input?: unknown };
  limit?: { context?: unknown; output?: unknown };
  capabilities?: {
    reasoning?: { supported?: unknown; effort?: unknown };
  };
}

// ============================================================================
// Proxy Config & Model Catalog
// ============================================================================

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

async function loadProxy() {
  try {
    const file = join(getAgentDir(), "models.json");
    const { providers } = JSON.parse(await readFile(file, "utf8"));
    const entry: unknown = providers?.[PROVIDER];
    if (!isObject(entry) || typeof entry.baseUrl !== "string") return;
    const baseUrl = entry.baseUrl.trim().replace(/\/+$/, "");
    if (!/^https?:\/\//i.test(baseUrl) || !URL.canParse(baseUrl)) return;
    const api = typeof entry.api === "string" && entry.api.trim();
    return { baseUrl, api: api || "openai-responses" };
  } catch {
    return;
  }
}

function buildOpenCodeThinkingLevelMap(
  effort: unknown,
): ProviderModelConfig["thinkingLevelMap"] {
  if (!Array.isArray(effort)) return undefined;
  const supported = new Set(
    effort.filter((e): e is string => typeof e === "string"),
  );
  if (!supported.size) return undefined;
  return {
    off: supported.has("none") ? "none" : null,
    minimal: supported.has("minimal") ? "minimal" : null,
    low: supported.has("low") ? "low" : null,
    medium: supported.has("medium") ? "medium" : null,
    high: supported.has("high") ? "high" : null,
    xhigh: supported.has("xhigh") ? "xhigh" : null,
    max: supported.has("max") ? "max" : null,
  };
}

function positiveFinite(value: unknown, fallback: number): number {
  return typeof value === "number" && Number.isFinite(value) && value > 0
    ? value
    : fallback;
}

function buildCatalog(
  ids: string[],
  openCodeCatalog?: Map<string, OpenCodeModelMeta>,
): ProviderModelConfig[] {
  const models: ProviderModelConfig[] = [];
  const unique = [...new Set(ids)].sort();
  const latestGptImage = unique
    .filter((id) => /^gpt-image-\d/.test(id))
    .sort((a, b) => {
      const version = (id: string) => id.split("-")[2] ?? "";
      return version(b).localeCompare(version(a), "en", { numeric: true });
    })[0];

  for (const id of unique) {
    if (id === latestGptImage || id === GEMINI_IMAGE) {
      models.push({
        type: "image",
        id,
        name: id,
        api: IMAGE_API,
        input: ["text"],
        output: ["image"],
        cost: COST,
      });
      continue;
    }

    if (id.startsWith(OPENCODE_PREFIX)) {
      const meta = openCodeCatalog?.get(id.slice(OPENCODE_PREFIX.length));
      if (meta) {
        if (meta.type !== "chat") continue;
        const reasoning = Boolean(meta.capabilities?.reasoning?.supported);
        const thinkingLevelMap = reasoning
          ? buildOpenCodeThinkingLevelMap(meta.capabilities?.reasoning?.effort)
          : undefined;
        const rawInput = meta.modalities?.input;
        const hasImage =
          Array.isArray(rawInput) &&
          rawInput.some((m) => typeof m === "string" && m.startsWith("image"));
        models.push({
          id,
          name: id,
          cost: COST,
          reasoning,
          ...(thinkingLevelMap && { thinkingLevelMap }),
          input: hasImage ? ["text", "image"] : ["text"],
          contextWindow: positiveFinite(meta.limit?.context, 500_000),
          maxTokens: positiveFinite(meta.limit?.output, 65_536),
        });
        continue;
      }
    }

    // CPA controls visibility; skip non-chat operations without an adapter.
    if (
      !id ||
      id === "codex-auto-review" ||
      /(?:^|-)(?:image|embedding|autocomplete)(?:-|$)/.test(id)
    )
      continue;

    // CPA lists IDs, not limits or capabilities. Pi requires these for chat.
    const gpt = GPT_CHAT.test(id);
    const reasoning =
      gpt || (id.startsWith("gemini-") && !id.startsWith("gemini-2."));
    models.push({
      id,
      name: id,
      cost: COST,
      reasoning,
      ...(reasoning && { thinkingLevelMap: { minimal: null, xhigh: "xhigh" } }),
      input: ["text", "image"],
      contextWindow: 500_000,
      maxTokens: gpt ? 128_000 : 65_536,
    });
  }
  return models;
}

async function fetchOpenCodeCatalog(
  signal?: AbortSignal,
): Promise<Map<string, OpenCodeModelMeta> | undefined> {
  signal?.throwIfAborted();
  try {
    const timeout = AbortSignal.timeout(5_000);
    const res = await fetch(OPENCODE_GO_MODELS_URL, {
      signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
      redirect: "error",
    });
    if (!res.ok) return undefined;
    const body = (await res.json()) as { data?: unknown };
    signal?.throwIfAborted();
    if (!Array.isArray(body?.data)) return undefined;
    const catalog = new Map<string, OpenCodeModelMeta>();
    for (const item of body.data) {
      if (isObject(item) && typeof item.id === "string" && item.id) {
        catalog.set(item.id, item as OpenCodeModelMeta);
      }
    }
    return catalog;
  } catch {
    signal?.throwIfAborted();
    return undefined;
  }
}

async function discover(
  baseUrl: string,
  credential?: Credential,
  signal?: AbortSignal,
): Promise<ProviderModelConfig[]> {
  signal?.throwIfAborted();
  if (credential?.type !== "api_key" || !credential.key) return [];
  // CPA scopes the catalog to the current key. Never reuse a provider snapshot.
  try {
    const timeout = AbortSignal.timeout(5_000);
    const res = await fetch(`${baseUrl}/models`, {
      headers: { Authorization: `Bearer ${credential.key}` },
      signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
      redirect: "error",
    });
    if (!res.ok) return [];
    const { data } = (await res.json()) as { data: { id: string }[] };
    signal?.throwIfAborted();
    const ids = data.map((m) => m.id).filter((id) => typeof id === "string");
    const openCodeCatalog = ids.some((id) => id.startsWith(OPENCODE_PREFIX))
      ? await fetchOpenCodeCatalog(signal)
      : undefined;
    return buildCatalog(ids, openCodeCatalog);
  } catch {
    signal?.throwIfAborted();
    return [];
  }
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
  if (id === GEMINI_IMAGE) {
    return {
      url: new URL(`/v1beta/models/${id}:generateContent`, baseUrl),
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
    url: `${baseUrl}/images/generations`,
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

const imageProvider: ProviderImages = {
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
        model.baseUrl.replace(/\/+$/, ""),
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
};

// ============================================================================
// Extension Entrypoint
// ============================================================================

export default async function (pi: ExtensionAPI) {
  const config = await loadProxy();
  if (!config) return;
  const { baseUrl, api } = config;
  let current = readStoredCredential(PROVIDER);
  let models = await discover(baseUrl, current);
  pi.registerProvider(PROVIDER, {
    baseUrl,
    api,
    models,
    images: { [IMAGE_API]: imageProvider },
    async refreshModels({ allowNetwork, credential, signal }) {
      // Pi refreshes offline immediately after registration.
      if (allowNetwork) {
        models = await discover(baseUrl, credential, signal);
        current = credential;
      } else if (
        credential?.type !== "api_key" ||
        current?.type !== "api_key" ||
        credential.key !== current.key
      ) {
        models = [];
      }
      return models;
    },
  });

  // Offer hosted search to GPT chat models through the proxy's Responses API.
  if (api !== "openai-responses") return;
  pi.on("before_provider_request", ({ payload }, { model }) => {
    if (
      model?.provider !== PROVIDER ||
      model.api !== api ||
      !GPT_CHAT.test(model.id) ||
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
      tools: [...tools, { type: "web_search" }],
    };
  });
}
