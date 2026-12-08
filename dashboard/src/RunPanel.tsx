import { useState } from "react";
import { startRun, type AgentStatus, type Run } from "./api";
import { TodoChip } from "./Chip";

interface Props {
  run: Run | null;
  agent: AgentStatus;
  waiting: number;
  unfinished: number;
  onStarted: () => void;
}

export function RunPanel({
  run,
  agent,
  waiting,
  unfinished,
  onStarted,
}: Readonly<Props>) {
  const [cap, setCap] = useState(5);
  const [error, setError] = useState<string | null>(null);
  const stopped = run?.status === "running" && !agent.working;
  const nothingToDo = waiting === 0 && unfinished === 0 && !stopped;

  const start = () => {
    setError(null);
    startRun(cap).then(onStarted, (problem: unknown) => {
      setError(String(problem));
    });
  };

  return (
    <section className="panel">
      <h2>Agent run</h2>
      <div className="row">
        <label>
          Claims to work{" "}
          <input
            type="number"
            min={1}
            max={Math.max(waiting, 1)}
            value={cap}
            onChange={(event) => {
              setCap(Number(event.target.value));
            }}
          />
        </label>
        <button
          type="button"
          disabled={agent.working || nothingToDo || cap < 1}
          onClick={start}
        >
          Run queue
        </button>
        {agent.working ? <span className="muted">Working</span> : null}
        {agent.up ? null : (
          <span className="muted">The agent is not running</span>
        )}
      </div>
      {stopped ? (
        <p className="muted">
          Run {run.id} was stopped. Run queue finishes it, with its cap of{" "}
          {run.cap} claims.
        </p>
      ) : null}
      {error ? <p className="alert">{error}</p> : null}
      {run ? (
        <>
          <h3>To-do list</h3>
          {run.todos.length === 0 ? (
            <p className="muted">The agent has not planned its work yet.</p>
          ) : (
            <ul className="todos">
              {run.todos.map((todo) => {
                const id = /CLM-\d+/.exec(todo.text)?.[0];
                return (
                  <li key={todo.text}>
                    <span>
                      {id ? (
                        <>
                          <a href={`#/claims/${id}`} className="mono">
                            {id}
                          </a>
                          {todo.text.replace(id, "")}
                        </>
                      ) : (
                        todo.text
                      )}
                    </span>
                    <TodoChip status={todo.status} />
                  </li>
                );
              })}
            </ul>
          )}
          {run.status === "running" ? null : (
            <>
              <h3>Summary</h3>
              <p className="summary">{run.summary}</p>
              {run.missed.length > 0 ? (
                <p className="alert">
                  The run ended with waiting claims it could have worked:{" "}
                  {run.missed.join(", ")}
                </p>
              ) : null}
            </>
          )}
        </>
      ) : null}
    </section>
  );
}
