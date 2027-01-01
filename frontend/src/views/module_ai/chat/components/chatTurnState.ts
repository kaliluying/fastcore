import { ref } from "vue";
import type { ChatProcessStage } from "../types";

export interface ChatTurn {
  readonly id: string;
  readonly messageId: string;
  readonly runId?: string;
  readonly isResume: boolean;
  readonly epoch: number;
  readonly controller: AbortController;
}

export function isTurnFrame(turn: ChatTurn, event: Record<string, unknown>): boolean {
  if (!turn.isResume) return event.request_id === turn.id;
  if (event.agent_run_id === undefined) return true;
  return event.agent_run_id === turn.runId;
}

export function createChatTurnState() {
  const sending = ref(false);
  const processStage = ref<ChatProcessStage>("idle");
  let activeTurn: ChatTurn | null = null;
  let epoch = 0;

  const startTurn = (input: {
    id: string;
    messageId: string;
    runId?: string;
    isResume?: boolean;
    stage: ChatProcessStage;
  }): ChatTurn => {
    activeTurn?.controller.abort();
    const turn: ChatTurn = {
      id: input.id,
      messageId: input.messageId,
      runId: input.runId,
      isResume: Boolean(input.isResume),
      epoch,
      controller: new AbortController(),
    };
    activeTurn = turn;
    sending.value = true;
    processStage.value = input.stage;
    return turn;
  };

  const activeTurnFor = () => activeTurn;
  const isCurrentTurn = (turn: ChatTurn) => activeTurn === turn && turn.epoch === epoch;
  const acceptsFrame = (turn: ChatTurn, event: Record<string, unknown>) =>
    isCurrentTurn(turn) && isTurnFrame(turn, event);

  const finishTurn = (turn: ChatTurn, stage: ChatProcessStage = "idle") => {
    if (activeTurn !== turn) return false;
    activeTurn = null;
    sending.value = false;
    processStage.value = stage;
    return true;
  };

  const stop = () => {
    const turn = activeTurn;
    activeTurn = null;
    turn?.controller.abort();
    sending.value = false;
    processStage.value = "idle";
    return turn;
  };

  const invalidateSession = () => {
    epoch += 1;
    return stop();
  };

  const getSessionEpoch = () => epoch;
  const isSessionCurrent = (value: number) => value === epoch;

  return {
    sending,
    processStage,
    startTurn,
    activeTurnFor,
    isCurrentTurn,
    acceptsFrame,
    finishTurn,
    stop,
    invalidateSession,
    getSessionEpoch,
    isSessionCurrent,
  };
}

export type ChatTurnState = ReturnType<typeof createChatTurnState>;
