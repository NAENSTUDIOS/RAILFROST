import { describe, it, expect, vi, afterEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { PassengerMobilePage } from "../src/pages/PassengerMobilePage";
import type { PassengerSession } from "../src/api/cognitoAuth";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("Stage 9 Passenger Notifications & Station Facilities UI", () => {
  it("fetches /v1/stations/{stationId}/facilities and /v1/passenger/notifications cleanly", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes("/v1/stations/DEMO-STN-03/facilities")) {
        return new Response(
          JSON.stringify({ station_id: "DEMO-STN-03", facilities: [{ id: "LIFT-1", status: "OPERATIONAL" }] }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.includes("/v1/passenger/notifications")) {
        return new Response(
          JSON.stringify({
            notifications: [{ notification_id: "n-1", title: "Platform Update", message: "Proceed to Platform 2." }],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response("{}", { status: 404 });
    });

    const mockSession = {
      email: "traveler@example.com",
      sub: "pax-1",
      groups: ["passenger"],
      idToken: "mock-id-token",
      refreshToken: "mock-refresh-token",
      hasPassengerRole: true,
      expiresAtEpoch: Math.floor(Date.now() / 1000) + 3600,
      authFlow: "ALLOW_USER_SRP_AUTH",
    } as PassengerSession;

    render(
      <PassengerMobilePage
        scenario={null}
        isPolling={false}
        passengerSession={mockSession}
      />
    );

    fireEvent.click(screen.getByRole("button", { name: "Check DEMO-STN-03" }));
    await waitFor(() => {
      expect(screen.getByText(/DEMO-STN-03 Facilities Loaded/i)).toBeTruthy();
    });

    fireEvent.click(screen.getByRole("button", { name: "Refresh Alerts" }));
    await waitFor(() => {
      expect(screen.getByText(/Proceed to Platform 2\./i)).toBeTruthy();
    });

    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});


