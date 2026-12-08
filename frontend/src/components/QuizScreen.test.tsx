import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "@/api/errors";
import type { QuizResultResponse, QuizStartResponse } from "@/api/types";
import { QuizScreen } from "@/components/QuizScreen";

const START: QuizStartResponse = {
  session_id: "quiz_0001",
  document_id: "doc_abc123",
  total: 2,
  expires_in_seconds: 3600,
  questions: [
    {
      question_id: "qa_1",
      question: "What does the summary claim?",
      options: ["Nothing", "Something", "Everything", "Whatever"],
      section_id: "sec_warranty",
      page: 3,
    },
    {
      question_id: "qa_2",
      question: "Which option is correct here?",
      options: ["Alpha", "Beta", "Gamma", "Delta"],
      section_id: "sec_warranty",
      page: 4,
    },
  ],
};

const RESULT: QuizResultResponse = {
  session_id: "quiz_0001",
  document_id: "doc_abc123",
  score: 1,
  total: 2,
  results: [
    {
      question_id: "qa_1",
      question: "What does the summary claim?",
      chosen: 2,
      correct: true,
      correct_index: 2,
      correct_option: "Everything",
      citation: { section_id: "sec_warranty", title: "Warranty", page_start: 3, page_end: 5 },
    },
    {
      question_id: "qa_2",
      question: "Which option is correct here?",
      chosen: 0,
      correct: false,
      correct_index: 1,
      correct_option: "Beta",
      citation: { section_id: "sec_warranty", title: "Warranty", page_start: 4, page_end: 4 },
    },
  ],
};

function fakeClient(start: unknown, submit?: unknown, history?: unknown) {
  return {
    startQuiz: vi.fn(() =>
      start instanceof ApiError ? Promise.reject(start) : Promise.resolve(start as QuizStartResponse),
    ),
    submitQuiz: vi.fn(() =>
      submit instanceof ApiError ? Promise.reject(submit) : Promise.resolve(submit as QuizResultResponse),
    ),
    getQuizHistory: vi.fn(() =>
      history === undefined
        ? Promise.reject(new Error("no history"))
        : Promise.resolve(history as import("@/api/types").QuizHistoryResponse),
    ),
  } as unknown as import("@/api/client").ApiClient;
}

describe("QuizScreen (STORY-042)", () => {
  it("starts a quiz with the chosen question count", async () => {
    const user = userEvent.setup();
    const client = fakeClient(START);
    render(<QuizScreen client={client} documentId="doc_abc123" onClose={() => undefined} />);
    await user.click(screen.getByRole("button", { name: "Start quiz" }));
    await waitFor(() => expect(screen.getByText(/Question 1 of 2/)).toBeInTheDocument());
    expect(client.startQuiz).toHaveBeenCalledWith("doc_abc123", 10);
  });

  it("collects a choice per question and submits server-side", async () => {
    const user = userEvent.setup();
    const client = fakeClient(START, RESULT);
    render(<QuizScreen client={client} documentId="doc_abc123" onClose={() => undefined} />);
    await user.click(screen.getByRole("button", { name: "Start quiz" }));
    await waitFor(() => expect(screen.getByRole("radio", { name: /Everything/ })).toBeInTheDocument());
    await user.click(screen.getByRole("radio", { name: /Everything/ }));
    await user.click(screen.getByRole("button", { name: "Next question" }));
    await user.click(screen.getByRole("radio", { name: /Alpha/ }));
    await user.click(screen.getByRole("button", { name: "Submit now" }));
    await waitFor(() => expect(screen.getByText(/Score: 1\/2/)).toBeInTheDocument());
    // The failing question reveals the correct answer and its citation.
    expect(screen.getByText(/B\. Beta/)).toBeInTheDocument();
    expect(screen.getByText(/pages 4–4/)).toBeInTheDocument();
    expect(client.submitQuiz).toHaveBeenCalledWith(
      "doc_abc123",
      "quiz_0001",
      [
        { question_id: "qa_1", choice: 2 },
        { question_id: "qa_2", choice: 0 },
      ],
    );
  });

  it("surfaces a 404 problem when the document has no MCQ pairs yet", async () => {
    const user = userEvent.setup();
    const client = fakeClient(new ApiError({
      type: "https://api/problems/document-not-found",
      title: "Not Found",
      status: 404,
      code: "DOCUMENT_NOT_FOUND",
      detail: "This document has no multiple-choice study questions yet.",
    }));
    render(<QuizScreen client={client} documentId="doc_abc123" onClose={() => undefined} />);
    await user.click(screen.getByRole("button", { name: "Start quiz" }));
    await waitFor(() =>
      expect(screen.getByText(/no multiple-choice study questions/)).toBeInTheDocument(),
    );
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("deep-links a result's citation back to the document section", async () => {
    const user = userEvent.setup();
    const client = fakeClient(START, RESULT);
    const onJumpToSection = vi.fn();
    render(
      <QuizScreen
        client={client}
        documentId="doc_abc123"
        onClose={() => undefined}
        onJumpToSection={onJumpToSection}
      />,
    );
    await user.click(screen.getByRole("button", { name: "Start quiz" }));
    await waitFor(() => expect(screen.getByRole("radio", { name: /Everything/ })).toBeInTheDocument());
    await user.click(screen.getByRole("radio", { name: /Everything/ }));
    await user.click(screen.getByRole("button", { name: "Next question" }));
    await user.click(screen.getByRole("radio", { name: /Alpha/ }));
    await user.click(screen.getByRole("button", { name: "Submit now" }));
    await waitFor(() => expect(screen.getByText(/Score: 1\/2/)).toBeInTheDocument());
    const citation = screen.getByRole("button", { name: /Warranty · pages 4–4/ });
    await user.click(citation);
    expect(onJumpToSection).toHaveBeenCalledWith(RESULT.results[1]?.citation);
  });

  it("shows past attempts and the best score on the setup screen", async () => {
    const client = fakeClient(START, undefined, {
      document_id: "doc_abc123",
      attempts: [
        {
          session_id: "quiz_0002",
          score: 3,
          total: 5,
          created_at: new Date("2026-12-08T09:30:00Z").toISOString(),
        },
        {
          session_id: "quiz_0001",
          score: 1,
          total: 5,
          created_at: new Date("2026-12-07T09:30:00Z").toISOString(),
        },
      ],
      best_score: 3,
    });
    render(<QuizScreen client={client} documentId="doc_abc123" onClose={() => undefined} />);
    await waitFor(() => expect(screen.getByText("Your attempts")).toBeInTheDocument());
    expect(screen.getByText(/best 3\/5/)).toBeInTheDocument();
    expect(screen.getByText("3/5")).toBeInTheDocument();
    expect(screen.getByText("1/5")).toBeInTheDocument();
  });

  it("hides the history panel when there are no attempts", () => {
    const client = fakeClient(START, undefined, {
      document_id: "doc_abc123",
      attempts: [],
    });
    render(<QuizScreen client={client} documentId="doc_abc123" onClose={() => undefined} />);
    expect(screen.queryByText("Your attempts")).not.toBeInTheDocument();
  });
});
