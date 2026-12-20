import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RouteRoot } from "../src/app/RouteRoot";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("public Judge Preview route", () => {
  it("renders directly and after remount without auth or protected API calls", () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockRejectedValue(new Error("unexpected fetch"));
    window.history.pushState({}, "", "/judge");

    const firstRender = render(<RouteRoot />);
    expect(screen.getByText("JUDGE PREVIEW — READ ONLY — SYNTHETIC DEMONSTRATION DATA")).toBeInTheDocument();
    expect(screen.getAllByText("PRECOMPUTED DEMO SNAPSHOT").length).toBeGreaterThan(0);
    expect(screen.getByRole("link", { name: "Command Center Login" })).toHaveAttribute("href", "/");
    expect(screen.queryByLabelText(/Command Center Access Code/i)).not.toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(fetchSpy).not.toHaveBeenCalled();

    firstRender.unmount();
    render(<RouteRoot />);
    expect(screen.getByRole("heading", { name: "Judge Preview" })).toBeInTheDocument();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("renders all five precomputed engines and preserves explicit unknown and stale evidence", () => {
    window.history.pushState({}, "", "/judge/");
    render(<RouteRoot />);

    for (const name of ["FOGCAST", "FOGBRIDGE", "PLATFORMFLOW", "JOURNEYGUARD", "ALERT_GATE"]) {
      expect(screen.getByRole("heading", { name })).toBeInTheDocument();
    }
    expect(screen.getByText(/These are local deterministic engine outputs bundled for preview/i)).toBeInTheDocument();
    expect(screen.getAllByText("UNKNOWN").length).toBeGreaterThan(0);

    fireEvent.change(screen.getByRole("combobox", { name: "Select a demonstration scenario" }), {
      target: { value: "stale-hold" },
    });
    expect(screen.getAllByText("STALE").length).toBeGreaterThan(0);
    expect(screen.getAllByText("SUPPRESS").length).toBeGreaterThan(0);
  });

  it("provides only local scenario selection and reference links, with no mutation controls", () => {
    window.history.pushState({}, "", "/judge");
    render(<RouteRoot />);
    expect(screen.getByRole("link", { name: "Return to Command Center login" })).toHaveAttribute("href", "/");
    expect(screen.queryByRole("button", { name: /run|submit|start|pause|stop|replay|acknowledge/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  });
});
