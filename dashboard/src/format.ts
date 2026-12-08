import type { ClaimState, TodoStatus } from "./api";

const money = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
});

export const formatMoney = (amount: number) => money.format(amount);

const time = new Intl.DateTimeFormat("en-US", {
  dateStyle: "medium",
  timeStyle: "short",
});

export const formatTime = (at: string) => time.format(new Date(at));

export const STATES: ClaimState[] = [
  "waiting",
  "in_progress",
  "awaiting_sign_off",
  "decided",
  "needs_handler",
];

export const stateLabel: Record<ClaimState, string> = {
  waiting: "Waiting",
  in_progress: "In progress",
  awaiting_sign_off: "Waiting for sign-off",
  decided: "Decided",
  needs_handler: "Needs a handler",
};

export const todoLabel: Record<TodoStatus, string> = {
  todo: "To do",
  in_progress: "In progress",
  done: "Done",
  left_for_handler: "Left for a handler",
};

export const claimType = (type: string) =>
  type.charAt(0).toUpperCase() + type.slice(1).replaceAll("_", " ");
