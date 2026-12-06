import { render, screen } from "@testing-library/react";
import { IngestStepper } from "@/components/IngestStepper";
import type { IngestProgressEvent } from "@/api/types";

describe("IngestStepper (STORY-040 pipeline visibility)", () => {
  it("renders every pipeline stage", () => {
    render(<IngestStepper events={[]} />);
    expect(screen.getByText("Reading PDF")).toBeInTheDocument();
    expect(screen.getByText("Detecting structure")).toBeInTheDocument();
    expect(screen.getByText("Saving sections")).toBeInTheDocument();
    expect(screen.getByText("Embedding chunks")).toBeInTheDocument();
    expect(screen.getByText("Indexing vectors")).toBeInTheDocument();
    expect(screen.getByText("Writing study set")).toBeInTheDocument();
  });

  it("marks earlier stages done and the latest stage active", () => {
    render(
      <IngestStepper
        events={[
          { step: "parse", page_count: 7 },
          { step: "toc", sections: 7, fallback_only: false },
        ]}
      />,
    );
    // parse and toc each appear once; their detail captions show the counts.
    expect(screen.getByText("7 pages")).toBeInTheDocument();
    expect(screen.getByText("7 sections")).toBeInTheDocument();
    // Later stages are still pending (no detail captions rendered for them).
    expect(screen.queryByText("21 Q&A")).not.toBeInTheDocument();
  });

  it("shows the study-set pair count when the Q&A stage reports", () => {
    const events: IngestProgressEvent[] = [
      { step: "parse" },
      { step: "toc" },
      { step: "qa_dataset", pairs: 21 },
    ];
    render(<IngestStepper events={events} />);
    expect(screen.getByText("21 Q&A")).toBeInTheDocument();
  });
});
