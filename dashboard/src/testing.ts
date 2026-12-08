import { vi } from "vitest";
import type {
  Claim,
  ClaimSummary,
  Customer,
  Handler,
  Policy,
  Run,
} from "./api";

export interface Call {
  method: string;
  path: string;
  body: unknown;
}

type Route = object | (() => Response | object);

const isFactory = (route: Route): route is () => Response | object =>
  typeof route === "function";

/** Replace fetch with a fake backend. Routes are keyed "METHOD /path". */
export function mockApi(routes: Record<string, Route | undefined>): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      const body: unknown =
        typeof init?.body === "string" ? JSON.parse(init.body) : undefined;
      calls.push({ method, path, body });
      const route = routes[`${method} ${path}`];
      if (route === undefined) {
        return Promise.resolve(
          Response.json({ detail: "not found" }, { status: 404 }),
        );
      }
      const result = isFactory(route) ? route() : route;
      return Promise.resolve(
        result instanceof Response ? result : Response.json(result),
      );
    }),
  );
  return calls;
}

export const refusal = (detail: string) => () =>
  Response.json({ detail }, { status: 409 });

export const summary = (
  id: string,
  state: ClaimSummary["state"],
  amount = 420,
): ClaimSummary => ({
  claim_id: id,
  customer_id: "CUS-3001",
  customer_name: "Maya Patel",
  claim_type: "trip_delay",
  summary: "Flight canceled",
  amount_claimed: amount,
  state,
  attempts: 0,
});

export const claim = (over: Partial<Claim> = {}): Claim => ({
  ...summary("CLM-1001", "waiting"),
  policy_id: "POL-2001",
  submitted_on: "2026-06-24",
  incident_date: "2026-06-18",
  incident_location: "Rome, Italy",
  story: "My flight home was canceled.",
  items: [
    { description: "Airport hotel", category: "accommodation", amount: 245 },
  ],
  documents: [
    { name: "Hotel receipt", type: "receipt", content: "Paid $245.00." },
  ],
  decision: null,
  signed_off_by: null,
  payment: null,
  steps: [],
  ...over,
});

export const policy: Policy = {
  policy_id: "POL-2001",
  plan: "premium",
  add_ons: ["electronics_plus"],
  purchased_on: "2026-04-22",
  trip: {
    destination: "Rome, Italy",
    departs_on: "2026-06-10",
    returns_on: "2026-06-18",
    trip_cost: 3100,
  },
  travelers: ["Maya Patel"],
};

export const customer: Customer = {
  customer_id: "CUS-3001",
  name: "Maya Patel",
  customer_since: "2023-04-11",
  previous_claims: [
    {
      claim_id: "CLM-0412",
      filed_on: "2024-08-19",
      claim_type: "baggage_delay",
      summary: "Bag arrived late",
      outcome: "approved",
      amount_paid: 140,
    },
  ],
};

export const handlers: Handler[] = [
  {
    handler_id: "HND-01",
    name: "Dana Whitfield",
    role: "Senior Claims Handler",
    can_approve_over_limit: true,
  },
];

export const run = (over: Partial<Run> = {}): Run => ({
  id: 1,
  cap: 5,
  status: "complete",
  summary: "Worked 2 claims.",
  missed: [],
  todos: [],
  ...over,
});

export const claimRoutes = (c: Claim): Record<string, Route> => ({
  [`GET /api/claims/${c.claim_id}`]: c,
  "GET /api/policies/POL-2001": policy,
  "GET /api/customers/CUS-3001": customer,
  "GET /api/handlers": handlers,
});

export const idle = { up: true, working: false };
