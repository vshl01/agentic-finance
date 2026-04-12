import { request } from "undici";
import { env } from "../config/env";
import { Upstream } from "../lib/errors";
import { logger } from "../lib/logger";

export interface AiHistoryItem {
  role: "user" | "assistant" | "system";
  message: string;
}

export interface AiRespondRequest {
  conversationId: string;
  history: AiHistoryItem[];
  currentState: string;
  knownEntities?: Record<string, unknown>;
}

export interface AiRespondResponse {
  reply: string;
  nextState: string;
  entities: Record<string, unknown>;
  confidence: number;
}

export interface AiPlanRequest {
  conversationState: string;
  userProfile: {
    income?: number | null;
    loanAmount?: number | null;
    outstanding?: number | null;
    reason?: string | null;
  };
  history?: AiHistoryItem[];
}

export interface AiPlanResponse {
  type: "FULL" | "PARTIAL" | "DEFERRED" | "INSTALLMENT";
  amount: number;
  dueDate: string | null;
  installments?: number | null;
  rationale?: string;
}

export interface AiEvaluateRequest {
  conversation: AiHistoryItem[];
  expectedOutcome?: string;
  finalState?: string;
}

export interface AiEvaluateResponse {
  score: number;
  feedback: string;
  strengths?: string[];
  gaps?: string[];
}

async function callAi<T>(path: string, body: unknown, timeoutMs = 15_000): Promise<T> {
  const url = `${env.AI_SERVICE_URL}${path}`;
  try {
    const res = await request(url, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
      bodyTimeout: timeoutMs,
      headersTimeout: timeoutMs,
    });
    const text = await res.body.text();
    if (res.statusCode >= 400) {
      logger.warn({ status: res.statusCode, path, text }, "ai service error");
      throw Upstream(`AI service ${path} returned ${res.statusCode}`, { body: text });
    }
    return JSON.parse(text) as T;
  } catch (err) {
    if ((err as { code?: string }).code === "ERROR") throw err;
    logger.error({ err, path }, "ai client transport failure");
    throw Upstream(`Failed calling AI service ${path}`);
  }
}

export const aiClient = {
  respond: (body: AiRespondRequest) => callAi<AiRespondResponse>("/ai/respond", body),
  plan: (body: AiPlanRequest) => callAi<AiPlanResponse>("/ai/plan", body),
  evaluate: (body: AiEvaluateRequest) => callAi<AiEvaluateResponse>("/ai/evaluate", body),
};
