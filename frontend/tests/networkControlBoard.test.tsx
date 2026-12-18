import { render, screen, fireEvent } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { NetworkControlBoard } from "../src/components/NetworkControlBoard";

describe("NetworkControlBoard (Indian Railway Network & Control Chart)", () => {
  it("renders time-distance chart, passenger/freight runs, consignments, blocks, and level crossings", () => {
    const onAdvance = vi.fn();
    const state = {
      data_mode: "DEMO_DATA",
      clock: { service_date: "2026-12-18", sim_time_utc: "2026-12-18T06:15:00Z" },
      stations: [
        { station_id: "DEMO-STN-01", station_code: "NDLS-S" },
        { station_id: "DEMO-STN-02", station_code: "GZB-S" },
      ],
      runs: [
        {
          run_id: "RUN-1",
          train_number: "12001-SYN",
          train_class: "PASSENGER_EXPRESS",
          state: "AT_STATION",
          current_station_id: "DEMO-STN-02",
          delay_minutes: 0,
        },
        {
          run_id: "RUN-2",
          train_number: "FRT-401-SYN",
          train_class: "FREIGHT_CONTAINER",
          state: "HELD_FOR_CROSSING",
          current_station_id: "DEMO-STN-01",
          delay_minutes: 5,
        },
      ],
      consignments: [
        {
          consignment_id: "CNG-1",
          rake_id: "RAKE-BLC-401",
          wagon_count: 45,
          wagon_type: "BLC_CONTAINER",
          origin_terminal_id: "TERM-01",
          destination_terminal_id: "TERM-05",
          delivery_status: "IN_TRANSIT",
        },
      ],
      blocks: [
        { block_id: "BLK-02-03-SL", line_type: "SINGLE_LINE", occupied_by_run_id: "RUN-1" },
      ],
      level_crossings: [
        { crossing_id: "LC-01", road_name: "NH-24 Approach", gate_state: "CLOSED_LOCKED" },
      ],
      crossings_log: [],
    };

    render(
      <NetworkControlBoard
        networkState={state}
        onAdvanceClock={onAdvance}
        showOperatorDetails={true}
      />
    );

    expect(screen.getByRole("img", { name: /time-distance train graph/i })).toBeTruthy();
    expect(screen.getAllByText(/12001-SYN/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/FRT-401-SYN/).length).toBeGreaterThan(0);
    expect(screen.getByText(/RAKE-BLC-401/)).toBeTruthy();
    expect(screen.getByText(/BLK-02-03-SL/)).toBeTruthy();
    expect(screen.getByText(/CLOSED_LOCKED/)).toBeTruthy();
    expect(screen.getByText("DEMO_DATA")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /Advance Operating Clock/i }));
    expect(onAdvance).toHaveBeenCalledWith(15);
  });
});
