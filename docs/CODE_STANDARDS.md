# Code standards

1. Keep it simple, do not overcomplicate.
2. Comments only when necessary.
3. Be concise: a short README and no emojis.
4. IMPORTANT: avoid overly defensive code. Handle exceptions only when necessary.
5. Use uv: ALWAYS `uv run`, NEVER `python3`.
6. TypeScript: strict mode, never `any`.

## Design

7. Addresses and settings come from the environment, never from the code. Every part that reaches the backend uses the same variable.
8. One client per service. Everything that calls the backend goes through it; errors raise, and only the layer that talks to the model turns them into text.
9. Keep the layers apart: the backend owns the business rules and the questions about its data (which claims are waiting), the tools are thin calls to one operation, and the harness holds the model, the middleware and the agents.
10. Use the framework first. Before writing a loop, a closure or a parser, check what LangChain provides: middleware, `context_schema` with `ToolRuntime`, callbacks.
11. Pass state through the agent's context, not through closures, and never let the model choose what it must not: a claim agent gets its claim from the context.
12. Never branch on text meant for the model.
13. Fix an earlier shortcut when you build on it, rather than extending it.

## Agent instructions

14. Say what the agent is for, what a good result looks like, the rules it must keep and where to find things. Do not script the steps or name the order of the tools; the model has the judgement and the backend enforces the rules.
