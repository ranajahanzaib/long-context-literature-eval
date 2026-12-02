import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import Home from "./page";

describe("research overview", () => {
  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({
          source_acquired: true,
          processed_books: 100,
          approved_questions: 0,
          measured_runs: 0,
        }),
      } as Response),
    );
  });

  it("shows live corpus status without inventing benchmark results", async () => {
    render(<Home />);
    await waitFor(() =>
      expect(
        screen.getByText(/100 PG-19 books are processed locally/i),
      ).toBeInTheDocument(),
    );
    expect(screen.getByText("0 approved questions")).toBeInTheDocument();
    expect(screen.getByText("0 measured model runs")).toBeInTheDocument();
  });

  it("navigates to measurement and marks that section active", () => {
    const scrollIntoView = vi.fn();
    HTMLElement.prototype.scrollIntoView = scrollIntoView;
    render(<Home />);
    fireEvent.click(screen.getByRole("button", { name: /Method/ }));
    expect(scrollIntoView).toHaveBeenCalledOnce();
    expect(screen.getByRole("button", { name: /Method/ })).toHaveClass(
      "selected",
    );
  });
});
