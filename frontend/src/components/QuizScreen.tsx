import { useCallback, useEffect, useState } from "react";
import type { CSSProperties } from "react";
import type { ApiClient } from "@/api/client";
import { ApiError } from "@/api/errors";
import type {
  DocumentId,
  QuizCitation,
  QuizHistoryResponse,
  QuizResultItem,
  QuizResultResponse,
  QuizStartResponse,
} from "@/api/types";
import { Button } from "@/components/Button";

interface QuizScreenProps {
  client: ApiClient;
  documentId: DocumentId;
  /** Navigate back to the document view. */
  onClose: () => void;
  /** Jump to a result's source section in the document's TOC. */
  onJumpToSection?: (citation: QuizCitation) => void;
}

/** The three quiz phases: pick a size, answer, review. */
type QuizPhase =
  | { kind: "setup" }
  | { kind: "active"; quiz: QuizStartResponse; index: number; choices: Record<string, number> }
  | { kind: "grading" }
  | { kind: "results"; result: QuizResultResponse }
  | { kind: "error"; message: string };

/** Format an attempt timestamp as a short local date-time. */
function formatAttempt(timestamp: string): string {
  const date = new Date(timestamp);
  if (Number.isNaN(date.getTime())) {
    return timestamp;
  }
  return date.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/**
 * QuizScreen (STORY-042): interactive quiz over the document's auto-generated
 * MCQ study set. Starts a server-side session (answers withheld), collects
 * one choice per question, then grades server-side and reveals the answers
 * with a section citation per question so the reader can verify in context.
 *
 * @param client - The typed API client.
 * @param documentId - The document being quizzed.
 * @param onClose - Return to the document view.
 */
export function QuizScreen({ client, documentId, onClose, onJumpToSection }: QuizScreenProps): JSX.Element {
  const [phase, setPhase] = useState<QuizPhase>({ kind: "setup" });
  const [count, setCount] = useState<number>(10);
  const [history, setHistory] = useState<QuizHistoryResponse | null>(null);

  const loadHistory = useCallback(async (): Promise<void> => {
    try {
      setHistory(await client.getQuizHistory(documentId));
    } catch {
      // History is a nice-to-have; the quiz works without it.
      setHistory(null);
    }
  }, [client, documentId]);

  useEffect(() => {
    void loadHistory();
  }, [loadHistory]);

  const refreshAfterGrade = useCallback((): void => {
    void loadHistory();
  }, [loadHistory]);

  const start = useCallback(async (): Promise<void> => {
    setPhase({ kind: "grading" });
    try {
      const quiz = await client.startQuiz(documentId, count);
      setPhase({ kind: "active", quiz, index: 0, choices: {} });
    } catch (error) {
      setPhase({
        kind: "error",
        message: error instanceof ApiError ? error.problem.detail ?? error.problem.title : "Could not start the quiz.",
      });
    }
  }, [client, documentId, count]);

  const choose = useCallback(
    (questionId: string, choice: number): void => {
      setPhase((current) => {
        if (current.kind !== "active") {
          return current;
        }
        return {
          ...current,
          choices: { ...current.choices, [questionId]: choice },
        };
      });
    },
    [],
  );

  const advance = useCallback((): void => {
    setPhase((current) => {
      if (current.kind !== "active") {
        return current;
      }
      if (current.index + 1 < current.quiz.questions.length) {
        return { ...current, index: current.index + 1 };
      }
      return current;
    });
  }, []);

  const submit = useCallback(async (): Promise<void> => {
    const current = phase;
    if (current.kind !== "active") {
      return;
    }
    const answers = current.quiz.questions.map((question) => ({
      question_id: question.question_id,
      choice: current.choices[question.question_id] ?? 0,
    }));
    setPhase({ kind: "grading" });
    try {
      const result = await client.submitQuiz(documentId, current.quiz.session_id, answers);
      setPhase({ kind: "results", result });
      refreshAfterGrade();
    } catch (error) {
      setPhase({
        kind: "error",
        message: error instanceof ApiError ? error.problem.detail ?? error.problem.title : "Could not submit the quiz.",
      });
    }
  }, [client, documentId, phase, refreshAfterGrade]);

  if (phase.kind === "setup") {
    return (
      <section aria-label="Quiz setup" className="rounded-xl border border-border-default bg-surface-raised p-md">
        <h2 className="text-heading-2 font-bold text-text-primary">Quiz yourself</h2>
        <p className="mt-xs text-body-sm text-text-secondary">
          Multiple-choice questions generated from this document. Answers are graded
          server-side and revealed with the section they came from.
        </p>
        <div className="mt-md flex flex-wrap items-center gap-md">
          <label className="text-body-sm text-text-secondary" htmlFor="quiz-count">
            Questions
          </label>
          <select
            id="quiz-count"
            value={count}
            onChange={(event) => setCount(Number(event.target.value))}
            className="rounded-lg border border-border-default bg-surface-base px-sm py-xs text-body-sm text-text-primary"
          >
            {[5, 10, 15, 20].map((option) => (
              <option key={option} value={option}>
                {option}
              </option>
            ))}
          </select>
          <Button onClick={() => void start()}>Start quiz</Button>
          <Button onClick={onClose}>Back to document</Button>
        </div>
        {history !== null && history.attempts.length > 0 ? (
          <div className="mt-md rounded-lg border border-border-default bg-surface-base p-sm">
            <p className="text-body-sm font-medium text-text-primary">
              Your attempts
              {history.best_score !== undefined ? (
                <span className="ml-sm text-text-secondary">
                  best {history.best_score}/
                  {history.attempts[0]?.total ?? ""}
                </span>
              ) : null}
            </p>
            <ul className="mt-xs flex flex-col gap-xs">
              {history.attempts.map((attempt) => (
                <li
                  key={attempt.session_id}
                  className="flex items-center justify-between text-body-sm text-text-secondary"
                >
                  <span>{formatAttempt(attempt.created_at)}</span>
                  <span className={
                    attempt.score !== undefined && attempt.score * 2 >= attempt.total
                      ? "font-medium text-text-primary"
                      : ""
                  }>
                    {attempt.score ?? "-"}/{attempt.total}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </section>
    );
  }

  if (phase.kind === "grading") {
    return (
      <section aria-label="Quiz in progress" className="rounded-xl border border-border-default bg-surface-raised p-md">
        <p className="text-body text-text-secondary">Working&hellip;</p>
      </section>
    );
  }

  if (phase.kind === "error") {
    return (
      <section aria-label="Quiz error" className="rounded-xl border border-border-default bg-surface-raised p-md">
        <p className="text-body text-error" role="alert">
          {phase.message}
        </p>
        <div className="mt-md flex gap-sm">
          <Button onClick={() => setPhase({ kind: "setup" })}>Try again</Button>
          <Button onClick={onClose}>Back to document</Button>
        </div>
      </section>
    );
  }

  if (phase.kind === "results") {
    const percent = Math.round((phase.result.score / phase.result.total) * 100);
    return (
      <section aria-label="Quiz results" className="rise-in rounded-xl border border-border-default bg-surface-raised p-md shadow-elevation-1">
        {/* The one place the highlight earns its keep: your score, marked. */}
        <div className="flex items-center gap-lg">
          <div
            role="img"
            aria-label={`Score ${phase.result.score} out of ${phase.result.total}, ${percent} percent`}
            className="score-ring flex h-20 w-20 shrink-0 items-center justify-center rounded-full"
            style={{ "--score-pct": percent } as CSSProperties}
          >
            <span className="flex h-16 w-16 items-center justify-center rounded-full bg-surface-raised text-heading-3 font-bold text-text-primary">
              {percent}%
            </span>
          </div>
          <div>
            <h2 className="font-display text-heading-2 font-bold text-text-primary">
              <span className="hl-mark">
                {phase.result.score}/{phase.result.total}
              </span>{" "}
              correct
            </h2>
            <p className="mt-xs text-body-sm text-text-secondary">
              {percent >= 70
                ? "Strong run - the sections you missed are marked below."
                : "Every answer cites its section, so you can reread and retry."}
            </p>
          </div>
        </div>
        <ol className="mt-md flex flex-col gap-md">
          {phase.result.results.map((item: QuizResultItem) => (
            <li
              key={item.question_id}
              className="rounded-lg border border-border-default bg-surface-base p-sm"
            >
              <p className="text-body-sm font-medium text-text-primary">
                {item.correct ? "\u2713" : "\u2717"} {item.question}
              </p>
              {!item.correct ? (
                <p className="mt-xs text-body-sm text-text-secondary">
                  You chose {String.fromCharCode(65 + item.chosen)} &mdash; the correct
                  answer is <strong className="text-text-primary">{String.fromCharCode(65 + item.correct_index)}. {item.correct_option}</strong>.
                </p>
              ) : null}
              <p className="mt-xs text-body-sm text-text-secondary">
                Source:{" "}
                {onJumpToSection !== undefined ? (
                  <button
                    type="button"
                    onClick={() => onJumpToSection(item.citation)}
                    className="rounded font-medium text-accent-primary underline decoration-dotted underline-offset-2 hover:bg-surface-hover"
                  >
                    {item.citation.title} &middot; pages {item.citation.page_start}
                    &ndash;{item.citation.page_end}
                  </button>
                ) : (
                  <span>
                    {item.citation.title} &middot; pages {item.citation.page_start}
                    &ndash;{item.citation.page_end}
                  </span>
                )}
              </p>
            </li>
          ))}
        </ol>
        <div className="mt-md flex gap-sm">
          <Button onClick={() => setPhase({ kind: "setup" })}>New quiz</Button>
          <Button onClick={onClose}>Back to document</Button>
        </div>
      </section>
    );
  }

  // phase.kind === "active"
  const active = phase;
  const question = active.quiz.questions[active.index];
  if (question === undefined) {
    // Defensive: an out-of-range index (server shrank the set mid-flight).
    return (
      <section aria-label="Quiz error" className="rounded-xl border border-border-default bg-surface-raised p-md">
        <p className="text-body text-error" role="alert">
          This question is unavailable.
        </p>
        <div className="mt-md flex gap-sm">
          <Button onClick={() => setPhase({ kind: "setup" })}>Try again</Button>
          <Button onClick={onClose}>Back to document</Button>
        </div>
      </section>
    );
  }
  const chosen = active.choices[question.question_id];
  const last = active.index + 1 >= active.quiz.questions.length;
  const answeredCount = Object.keys(active.choices).length;
  const progressPct = Math.round(((active.index + 1) / active.quiz.questions.length) * 100);

  return (
    <section aria-label="Quiz question" className="rise-in rounded-xl border border-border-default bg-surface-raised p-md shadow-elevation-2">
      {/* Progress rail: the mark is literal here - how far through the quiz. */}
      <div className="flex items-center justify-between gap-md">
        <p className="text-body-sm font-medium text-text-secondary">
          Question {active.index + 1} of {active.quiz.questions.length}
        </p>
        <p className="text-caption font-semibold text-text-secondary">
          {answeredCount} answered
        </p>
      </div>
      <div
        role="progressbar"
        aria-valuenow={progressPct}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-label="Quiz progress"
        className="mt-xs h-1.5 w-full overflow-hidden rounded-full bg-surface-sunken"
      >
        <div
          className="h-full rounded-full bg-gradient-brand transition-[width] duration-500 ease-standard"
          style={{ width: `${progressPct}%` }}
        />
      </div>
      <h2 className="mt-md font-display text-heading-3 font-bold leading-snug text-text-primary">
        {question.question}
      </h2>
      <div role="radiogroup" aria-label="Answer options" className="mt-md flex flex-col gap-sm">
        {question.options.map((option, index) => {
          const selected = chosen === index;
          return (
            <button
              key={index}
              type="button"
              role="radio"
              aria-checked={selected}
              onClick={() => choose(question.question_id, index)}
              style={{ "--stagger-i": index } as CSSProperties}
              className={`rise-in min-h-[48px] rounded-lg border px-md py-sm text-left text-body-sm transition-[border-color,background-color,box-shadow,transform] duration-150 ease-standard hover:-translate-y-px ${
                selected
                  ? "border-accent-primary bg-accent-soft font-medium text-text-primary shadow-elevation-1 ring-1 ring-accent-primary"
                  : "border-border-default bg-surface-base text-text-primary hover:border-border-subtle hover:bg-surface-alt"
              }`}
            >
              <span
                aria-hidden="true"
                className={`mr-sm inline-flex h-6 w-6 items-center justify-center rounded-full text-caption font-bold ${
                  selected
                    ? "bg-gradient-brand text-text-on-primary"
                    : "bg-surface-sunken text-text-secondary"
                }`}
              >
                {String.fromCharCode(65 + index)}
              </span>
              {option}
            </button>
          );
        })}
      </div>
      <div className="mt-md flex items-center justify-between gap-sm">
        <Button
          onClick={advance}
          disabled={chosen === undefined || last}
        >
          {last ? "Review & submit" : "Next question"}
        </Button>
        <Button onClick={() => void submit()}>Submit now</Button>
      </div>
    </section>
  );
}
