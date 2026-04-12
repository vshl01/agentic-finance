import { Router } from "express";
import { z } from "zod";
import { prisma } from "../lib/prisma";
import { requireAuth } from "../middleware/auth";
import { conversationMessageLimiter } from "../middleware/rateLimit";
import type { Prisma } from "@prisma/client";
import { BadRequest, Forbidden, NotFound } from "../lib/errors";
import { aiClient, type AiHistoryItem } from "../services/aiClient";
import {
  type ConversationState,
  isValidState,
  resolveNextState,
  TERMINAL_STATES,
} from "../domain/stateMachine";
import { logger } from "../lib/logger";

export const conversationsRouter = Router();
conversationsRouter.use(requireAuth);

const createSchema = z.object({
  loanId: z.string().uuid().optional(),
});

async function loadOwnedConversation(userId: string, id: string) {
  const c = await prisma.conversation.findUnique({
    where: { id },
    include: { messages: { orderBy: { createdAt: "asc" } }, loan: true },
  });
  if (!c) throw NotFound("Conversation not found");
  if (c.userId !== userId) throw Forbidden("Conversation belongs to another user");
  return c;
}

conversationsRouter.post("/", async (req, res) => {
  const body = createSchema.parse(req.body);
  if (body.loanId) {
    const loan = await prisma.loan.findUnique({ where: { id: body.loanId } });
    if (!loan || loan.userId !== req.user!.sub) {
      throw BadRequest("Loan not found or not owned by user");
    }
  }
  const convo = await prisma.conversation.create({
    data: {
      userId: req.user!.sub,
      loanId: body.loanId,
      state: "INIT",
      entities: {},
    },
  });
  res.status(201).json(convo);
});

conversationsRouter.get("/", async (req, res) => {
  const convos = await prisma.conversation.findMany({
    where: { userId: req.user!.sub },
    orderBy: { updatedAt: "desc" },
  });
  res.json({ conversations: convos });
});

conversationsRouter.get("/:id", async (req, res) => {
  const convo = await loadOwnedConversation(req.user!.sub, req.params.id);
  res.json(convo);
});

// --- Messaging orchestration ----------------------------------------------

const messageSchema = z.object({
  message: z.string().trim().min(1).max(4000),
});

conversationsRouter.post(
  "/:id/message",
  conversationMessageLimiter(),
  async (req, res) => {
    const { message } = messageSchema.parse(req.body);
    const convo = await loadOwnedConversation(req.user!.sub, req.params.id);

    if (TERMINAL_STATES.has(convo.state as ConversationState)) {
      throw BadRequest(`Conversation is ${convo.state}; cannot accept new messages`);
    }

    // 1. Persist the user message.
    await prisma.message.create({
      data: {
        conversationId: convo.id,
        role: "user",
        content: message,
        stateAtMessage: convo.state,
      },
    });

    // 2. Rehydrate history for the AI service. We re-read so the user message
    //    we just saved is included.
    const messages = await prisma.message.findMany({
      where: { conversationId: convo.id },
      orderBy: { createdAt: "asc" },
    });
    const history: AiHistoryItem[] = messages.map((m) => ({
      role: m.role as AiHistoryItem["role"],
      message: m.content,
    }));

    // 3. Call the AI brain.
    const ai = await aiClient.respond({
      conversationId: convo.id,
      history,
      currentState: convo.state,
      knownEntities: (convo.entities as Record<string, unknown>) ?? {},
    });

    // 4. Enforce state machine. AI suggestion is advisory only.
    const { next, overridden } = resolveNextState(
      convo.state as ConversationState,
      ai.nextState,
    );
    if (overridden) {
      logger.warn(
        { suggested: ai.nextState, current: convo.state, enforced: next },
        "AI suggested illegal state transition; falling back",
      );
    }

    // 5. Merge extracted entities (never drop what we already knew).
    //    Prisma's Json input type is stricter than Record<string, unknown>,
    //    so cast through InputJsonValue.
    const mergedEntities: Prisma.InputJsonValue = {
      ...((convo.entities as Record<string, unknown>) ?? {}),
      ...(ai.entities ?? {}),
    } as Prisma.InputJsonValue;

    // 6. Persist the assistant reply and the new state atomically.
    const [, updated] = await prisma.$transaction([
      prisma.message.create({
        data: {
          conversationId: convo.id,
          role: "assistant",
          content: ai.reply,
          stateAtMessage: next,
          confidence: ai.confidence,
        },
      }),
      prisma.conversation.update({
        where: { id: convo.id },
        data: { state: next, entities: mergedEntities },
      }),
    ]);

    res.json({
      reply: ai.reply,
      state: updated.state,
      entities: updated.entities,
      confidence: ai.confidence,
      suggestionOverridden: overridden,
    });
  },
);

// --- Plans ----------------------------------------------------------------

conversationsRouter.post("/:id/plans", async (req, res) => {
  const convo = await loadOwnedConversation(req.user!.sub, req.params.id);
  const entities = (convo.entities as Record<string, unknown>) ?? {};

  const plan = await aiClient.plan({
    conversationState: convo.state,
    userProfile: {
      income: typeof entities.income === "number" ? entities.income : null,
      loanAmount: convo.loan?.principal ?? null,
      outstanding: convo.loan?.outstanding ?? null,
      reason: typeof entities.reason === "string" ? entities.reason : null,
    },
    history: (
      await prisma.message.findMany({
        where: { conversationId: convo.id },
        orderBy: { createdAt: "asc" },
      })
    ).map((m) => ({ role: m.role as AiHistoryItem["role"], message: m.content })),
  });

  const created = await prisma.plan.create({
    data: {
      conversationId: convo.id,
      type: plan.type,
      amount: plan.amount,
      dueDate: plan.dueDate ? new Date(plan.dueDate) : null,
      installments: plan.installments ?? null,
      status: "PROPOSED",
      meta: { rationale: plan.rationale ?? null },
    },
  });

  res.status(201).json(created);
});

conversationsRouter.get("/:id/plans", async (req, res) => {
  const convo = await loadOwnedConversation(req.user!.sub, req.params.id);
  const plans = await prisma.plan.findMany({
    where: { conversationId: convo.id },
    orderBy: { createdAt: "desc" },
  });
  res.json({ plans });
});

// --- Insights (AI evaluation) --------------------------------------------

conversationsRouter.get("/:id/insights", async (req, res) => {
  const convo = await loadOwnedConversation(req.user!.sub, req.params.id);
  const history = convo.messages.map((m) => ({
    role: m.role as AiHistoryItem["role"],
    message: m.content,
  }));

  const insights = await aiClient.evaluate({
    conversation: history,
    finalState: convo.state,
    expectedOutcome: "plan_created",
  });

  res.json({
    conversationId: convo.id,
    state: convo.state,
    messageCount: convo.messages.length,
    ...insights,
  });
});

// Utility: defensive guard for the state query param if ever needed.
export function assertValidState(s: string): ConversationState {
  if (!isValidState(s)) throw BadRequest(`Unknown state: ${s}`);
  return s;
}
