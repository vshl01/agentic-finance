/**
 * Conversation state machine.
 *
 * The AI service *suggests* the next state; this module is the authority on
 * whether that transition is legal. Keeping this separate from the LLM is
 * what prevents model hallucinations from breaking business workflows.
 */

export const STATES = [
  "INIT",
  "COLLECTING_REASON",
  "COLLECTING_INCOME",
  "OFFERING_PLAN",
  "NEGOTIATING",
  "RESOLVED",
  "ESCALATED",
] as const;

export type ConversationState = (typeof STATES)[number];

export const TERMINAL_STATES: ReadonlySet<ConversationState> = new Set([
  "RESOLVED",
  "ESCALATED",
]);

/**
 * Adjacency table. Self-loops are implicit (staying in the same state is
 * always legal — e.g. the collector is still asking the user the same thing).
 * Escalation is always reachable from any non-terminal state.
 */
const TRANSITIONS: Record<ConversationState, ConversationState[]> = {
  INIT: ["COLLECTING_REASON", "ESCALATED"],
  COLLECTING_REASON: ["COLLECTING_INCOME", "ESCALATED"],
  COLLECTING_INCOME: ["OFFERING_PLAN", "ESCALATED"],
  OFFERING_PLAN: ["NEGOTIATING", "RESOLVED", "ESCALATED"],
  NEGOTIATING: ["OFFERING_PLAN", "RESOLVED", "ESCALATED"],
  RESOLVED: [],
  ESCALATED: [],
};

export function isValidState(s: string): s is ConversationState {
  return (STATES as readonly string[]).includes(s);
}

export function canTransition(from: ConversationState, to: ConversationState): boolean {
  if (from === to) return !TERMINAL_STATES.has(from);
  return TRANSITIONS[from].includes(to);
}

/**
 * Enforce a suggested transition. If the AI's suggestion is illegal, we fall
 * back to the current state rather than trusting the model blindly.
 */
export function resolveNextState(
  current: ConversationState,
  suggested: string | null | undefined,
): { next: ConversationState; overridden: boolean } {
  if (!suggested || !isValidState(suggested)) {
    return { next: current, overridden: Boolean(suggested) };
  }
  if (canTransition(current, suggested)) {
    return { next: suggested, overridden: false };
  }
  return { next: current, overridden: true };
}
