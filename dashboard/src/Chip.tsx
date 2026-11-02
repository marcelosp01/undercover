import type { ClaimState, TodoStatus } from "./api";
import { stateLabel, todoLabel } from "./format";

export function StateChip({ state }: Readonly<{ state: ClaimState }>) {
  return <span className={`chip state-${state}`}>{stateLabel[state]}</span>;
}

export function TodoChip({ status }: Readonly<{ status: TodoStatus }>) {
  return <span className={`chip todo-${status}`}>{todoLabel[status]}</span>;
}
