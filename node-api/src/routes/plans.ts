import { Router } from "express";
import { z } from "zod";
import { prisma } from "../lib/prisma";
import { requireAuth } from "../middleware/auth";
import { BadRequest, Forbidden, NotFound } from "../lib/errors";
import { resolveNextState, type ConversationState } from "../domain/stateMachine";

export const plansRouter = Router();
plansRouter.use(requireAuth);

const actionSchema = z.object({
  action: z.enum(["accept", "reject", "counter"]),
  counterAmount: z.number().positive().optional(),
  counterDueDate: z.coerce.date().optional(),
});

plansRouter.post("/:id/action", async (req, res) => {
  const body = actionSchema.parse(req.body);
  const plan = await prisma.plan.findUnique({
    where: { id: req.params.id },
    include: { conversation: true },
  });
  if (!plan) throw NotFound("Plan not found");
  if (plan.conversation.userId !== req.user!.sub) {
    throw Forbidden("Plan belongs to another user");
  }
  if (plan.status !== "PROPOSED" && plan.status !== "COUNTERED") {
    throw BadRequest(`Plan is ${plan.status}; cannot act on it`);
  }

  if (body.action === "accept") {
    const { next } = resolveNextState(
      plan.conversation.state as ConversationState,
      "RESOLVED",
    );
    const [updated] = await prisma.$transaction([
      prisma.plan.update({
        where: { id: plan.id },
        data: { status: "ACCEPTED" },
      }),
      prisma.conversation.update({
        where: { id: plan.conversationId },
        data: { state: next },
      }),
    ]);
    return res.json(updated);
  }

  if (body.action === "reject") {
    const updated = await prisma.plan.update({
      where: { id: plan.id },
      data: { status: "REJECTED" },
    });
    // Conversation drops into NEGOTIATING if it was OFFERING_PLAN.
    const { next } = resolveNextState(
      plan.conversation.state as ConversationState,
      "NEGOTIATING",
    );
    await prisma.conversation.update({
      where: { id: plan.conversationId },
      data: { state: next },
    });
    return res.json(updated);
  }

  // counter
  if (!body.counterAmount) throw BadRequest("counterAmount required for counter");
  const updated = await prisma.plan.update({
    where: { id: plan.id },
    data: {
      status: "COUNTERED",
      amount: body.counterAmount,
      dueDate: body.counterDueDate ?? plan.dueDate,
    },
  });
  const { next } = resolveNextState(
    plan.conversation.state as ConversationState,
    "NEGOTIATING",
  );
  await prisma.conversation.update({
    where: { id: plan.conversationId },
    data: { state: next },
  });
  return res.json(updated);
});
