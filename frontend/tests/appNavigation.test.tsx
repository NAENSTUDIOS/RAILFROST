import { describe, it, expect } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { App } from "../src/app/App";

describe("RAILFROST 2-Dashboard Navigation & 8-Section Command Center", () => {
  it("exposes exactly 2 top-level dashboards and 8 distinct Command Center sections", () => {
    render(<App />);

    const primaryNav = screen.getByRole("navigation", { name: "Primary dashboard switcher" });
    const topButtons = primaryNav.querySelectorAll("button");
    expect(topButtons).toHaveLength(2);
    expect(screen.getByRole("button", { name: "Command Center" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Passenger Dashboard" })).toBeTruthy();

    const sectionNav = screen.getByRole("navigation", { name: "Railway Team Dashboard sections" });
    const sectionButtons = sectionNav.querySelectorAll("button");
    expect(sectionButtons).toHaveLength(8);

    // Verify distinct rendering across sections
    fireEvent.click(screen.getByRole("button", { name: "Network Operations" }));
    expect(screen.getByText(/Network Operations — Corridor Control/i)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Autonomous Intelligence" }));
    expect(screen.getByText(/Autonomous Intelligence \(Advisory Only\)/i)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Passenger Impact" }));
    expect(screen.getByText(/Passenger Impact — Live Interlinked View/i)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Stations & Facilities" }));
    expect(screen.getByText(/Stations & Facilities \(Live API\)/i)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Evidence / Approvals / Audit" }));
    expect(screen.getByText(/Evidence, Approvals & Audit Trail/i)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Data Sources & Settings" }));
    expect(screen.getByText(/Data Sources & Synthetic Governance/i)).toBeTruthy();

    // Switching to Passenger Dashboard hides the 8-section Command Center bar
    fireEvent.click(screen.getByRole("button", { name: "Passenger Dashboard" }));
    expect(screen.queryByRole("navigation", { name: "Railway Team Dashboard sections" })).toBeNull();
  });
});

