import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import { CopyCitation } from "./CopyCitation";

const citation = "BG 2.47, Gita Press, 1923. E. Arnold.";

function stubClipboard(clipboard: { writeText: (text: string) => Promise<void> } | undefined) {
  vi.stubGlobal("navigator", { clipboard });
}

async function clickCopy() {
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "Copy citation" }));
  });
}

beforeEach(async () => {
  await i18n.changeLanguage("en");
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("CopyCitation", () => {
  it("copies the citation and shows Copied for 2 seconds", async () => {
    vi.useFakeTimers();
    const writeText = vi.fn(async () => {});
    stubClipboard({ writeText });
    render(<CopyCitation citation={citation} />);
    await clickCopy();
    expect(writeText).toHaveBeenCalledWith(citation);
    expect(screen.getByRole("status")).toHaveTextContent("Copied");
    act(() => {
      vi.advanceTimersByTime(1999);
    });
    expect(screen.getByRole("status")).toHaveTextContent("Copied");
    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(screen.getByRole("status")).toBeEmptyDOMElement();
  });

  it("starts the 2 seconds again after a second click", async () => {
    vi.useFakeTimers();
    stubClipboard({ writeText: async () => {} });
    render(<CopyCitation citation={citation} />);
    await clickCopy();
    act(() => {
      vi.advanceTimersByTime(1500);
    });
    await clickCopy();
    act(() => {
      vi.advanceTimersByTime(1500);
    });
    expect(screen.getByRole("status")).toHaveTextContent("Copied");
    act(() => {
      vi.advanceTimersByTime(500);
    });
    expect(screen.getByRole("status")).toBeEmptyDOMElement();
  });

  it("shows the citation text when the browser refuses the copy", async () => {
    stubClipboard({ writeText: () => Promise.reject(new Error("denied")) });
    render(<CopyCitation citation={citation} />);
    await clickCopy();
    expect(screen.getByText(citation)).toBeInTheDocument();
    expect(screen.queryByText("Copied")).not.toBeInTheDocument();
  });

  it("shows the citation text when there is no clipboard", async () => {
    stubClipboard(undefined);
    render(<CopyCitation citation={citation} />);
    await clickCopy();
    expect(screen.getByText(citation)).toBeInTheDocument();
    expect(screen.queryByText("Copied")).not.toBeInTheDocument();
  });
});
