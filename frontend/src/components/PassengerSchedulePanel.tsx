import { useCallback, useEffect, useState } from "react";
import type { RailfrostApiClient } from "../api/client";
import type { PassengerSession } from "../api/cognitoAuth";
import type { PassengerItineraryRecord } from "../api/contracts";
import { translateApiError } from "../api/errorMessages";

interface ScheduleStop {
  stop_id: string;
  stop_name: string;
  stop_sequence: number;
  arrival_at?: string | null;
  departure_at?: string | null;
}

interface PassengerService {
  trip_instance_id: string;
  service_date: string;
  route_name?: string;
  route_short_name?: string | null;
  route_long_name?: string | null;
  headsign?: string | null;
  origin_stop_name?: string;
  destination_stop_name?: string;
  stops: ScheduleStop[];
}

interface DraftItineraryLeg {
  trip_instance_id: string;
  service_date: string;
  board_stop_id: string;
  board_stop_sequence: number;
  alight_stop_id: string;
  alight_stop_sequence: number;
  board_stop_name: string;
  alight_stop_name: string;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function parseService(value: unknown): PassengerService | null {
  if (!isRecord(value) || typeof value.trip_instance_id !== "string" ||
      typeof value.service_date !== "string" || !Array.isArray(value.stops)) {
    return null;
  }

  const stops = value.stops.filter((stop): stop is ScheduleStop =>
    isRecord(stop) &&
    typeof stop.stop_id === "string" &&
    typeof stop.stop_name === "string" &&
    typeof stop.stop_sequence === "number"
  );

  if (stops.length < 2) return null;

  return {
    trip_instance_id: value.trip_instance_id,
    service_date: value.service_date,
    route_name: typeof value.route_name === "string" ? value.route_name : undefined,
    route_short_name: typeof value.route_short_name === "string" ? value.route_short_name : null,
    route_long_name: typeof value.route_long_name === "string" ? value.route_long_name : null,
    headsign: typeof value.headsign === "string" ? value.headsign : null,
    origin_stop_name: typeof value.origin_stop_name === "string" ? value.origin_stop_name : undefined,
    destination_stop_name: typeof value.destination_stop_name === "string" ? value.destination_stop_name : undefined,
    stops,
  };
}

function parseItinerary(value: unknown): value is PassengerItineraryRecord {
  return isRecord(value) &&
    typeof value.journey_id === "string" &&
    Array.isArray(value.legs) &&
    Array.isArray(value.connections);
}

function localServiceDate(): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(new Date());
}

function formatScheduleTime(value: string | null | undefined): string {
  if (!value) return "Not supplied";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return `${new Intl.DateTimeFormat("en-IN", {
    timeZone: "Asia/Kolkata",
    hour: "2-digit",
    minute: "2-digit",
    hour12: true,
  }).format(parsed)} IST`;
}

export interface PassengerSchedulePanelProps {
  apiClient: RailfrostApiClient;
  passengerSession: PassengerSession;
}

export function PassengerSchedulePanel({
  apiClient,
  passengerSession,
}: PassengerSchedulePanelProps) {
  const [serviceDate, setServiceDate] = useState(localServiceDate);
  const [services, setServices] = useState<PassengerService[]>([]);
  const [savedItineraries, setSavedItineraries] = useState<PassengerItineraryRecord[]>([]);
  const [availabilityMessage, setAvailabilityMessage] = useState<string | null>(null);
  const [availabilityStatus, setAvailabilityStatus] = useState<string | null>(null);
  const [selectedStops, setSelectedStops] = useState<Record<string, {
    boardStopId: string;
    alightStopId: string;
  }>>({});
  const [isSearching, setIsSearching] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);
  const [draftLegs, setDraftLegs] = useState<DraftItineraryLeg[]>([]);
  const [isSavingDraft, setIsSavingDraft] = useState(false);
  const [expandedItineraryId, setExpandedItineraryId] = useState<string | null>(null);
  const [expandedItinerary, setExpandedItinerary] =
    useState<PassengerItineraryRecord | null>(null);
  const [loadingItineraryId, setLoadingItineraryId] = useState<string | null>(null);

  const loadSavedItineraries = useCallback(async () => {
    if (!passengerSession.idToken) return;
    const response = await apiClient.listPassengerItineraries(passengerSession.idToken);
    setSavedItineraries(response.itineraries.filter(parseItinerary));
  }, [apiClient, passengerSession.idToken]);

  useEffect(() => {
    void loadSavedItineraries().catch(() => undefined);
  }, [loadSavedItineraries]);

  const searchServices = async () => {
    setIsSearching(true);
    setErrorMessage(null);
    setSuccessMessage(null);
    setAvailabilityMessage(null);
    setServices([]);

    try {
      const response = await apiClient.searchPassengerServices(passengerSession.idToken, {
        service_date: serviceDate,
        limit: 50,
      });
      const parsedServices = (response.services ?? [])
        .map(parseService)
        .filter((service): service is PassengerService => service !== null);

      setServices(parsedServices);
      setAvailabilityStatus(response.availability_status ?? response.data_mode);
      setAvailabilityMessage(
        response.message ??
        (parsedServices.length > 0
          ? `${parsedServices.length} scheduled service(s) returned.`
          : "No published services were returned for this date.")
      );

      setSelectedStops(Object.fromEntries(parsedServices.map((service) => [
        service.trip_instance_id,
        {
          boardStopId: service.stops[0]?.stop_id ?? "",
          alightStopId: service.stops[service.stops.length - 1]?.stop_id ?? "",
        },
      ])));
    } catch (error) {
      setErrorMessage(translateApiError(error).passengerMessage);
    } finally {
      setIsSearching(false);
    }
  };

  const addServiceToDraft = (service: PassengerService) => {
    const selection = selectedStops[service.trip_instance_id];
    if (!selection) {
      setErrorMessage("Choose boarding and alighting stops first.");
      return;
    }
    if (draftLegs.length >= 25) {
      setErrorMessage("An itinerary can contain at most 25 legs.");
      return;
    }
    if (draftLegs.some((leg) => leg.trip_instance_id === service.trip_instance_id)) {
      setErrorMessage("This trip is already in the draft.");
      return;
    }

    const board = service.stops.find((stop) => stop.stop_id === selection.boardStopId);
    const alight = service.stops.find((stop) => stop.stop_id === selection.alightStopId);

    if (!board || !alight || board.stop_sequence >= alight.stop_sequence) {
      setErrorMessage("Choose a boarding stop before the alighting stop.");
      return;
    }

    const previous = draftLegs[draftLegs.length - 1];
    if (previous && previous.alight_stop_id !== board.stop_id) {
      setErrorMessage("This leg does not connect to the previous leg's alighting stop.");
      return;
    }

    setDraftLegs((current) => [...current, {
      trip_instance_id: service.trip_instance_id,
      service_date: service.service_date,
      board_stop_id: board.stop_id,
      board_stop_sequence: board.stop_sequence,
      alight_stop_id: alight.stop_id,
      alight_stop_sequence: alight.stop_sequence,
      board_stop_name: board.stop_name,
      alight_stop_name: alight.stop_name,
    }]);
    setErrorMessage(null);
    setSuccessMessage("Journey leg added to draft.");
  };

  const removeDraftLeg = (index: number) => {
    setDraftLegs((current) => current.filter((_, i) => i !== index));
  };

  const moveDraftLeg = (index: number, direction: -1 | 1) => {
    setDraftLegs((current) => {
      const destination = index + direction;
      if (destination < 0 || destination >= current.length) return current;
      const next = [...current];
      const first = next[index];
      const second = next[destination];
      if (!first || !second) return current;
      next[index] = second;
      next[destination] = first;
      return next;
    });
  };

  const draftConnectionsValid = draftLegs.every(
    (leg, index) =>
      index === 0 ||
      draftLegs[index - 1]?.alight_stop_id === leg.board_stop_id
  );

  const saveDraftItinerary = async () => {
    if (draftLegs.length === 0 || !draftConnectionsValid) {
      setErrorMessage("Add connected journey legs before saving.");
      return;
    }

    setIsSavingDraft(true);
    setErrorMessage(null);

    try {
      const response = await apiClient.selectPassengerJourney({
        legs: draftLegs.map((leg) => ({
          trip_instance_id: leg.trip_instance_id,
          service_date: leg.service_date,
          board_stop_id: leg.board_stop_id,
          board_stop_sequence: leg.board_stop_sequence,
          alight_stop_id: leg.alight_stop_id,
          alight_stop_sequence: leg.alight_stop_sequence,
        })),
      }, passengerSession.idToken);

      setSavedItineraries((current) => [
        response.journey,
        ...current.filter((item) => item.journey_id !== response.journey.journey_id),
      ]);
      setDraftLegs([]);
      setSuccessMessage(
        "Synthetic itinerary saved. Transfer feasibility remains UNKNOWN until verified."
      );
    } catch (error) {
      setErrorMessage(translateApiError(error).passengerMessage);
    } finally {
      setIsSavingDraft(false);
    }
  };

  const openItineraryDetails = async (journeyId: string) => {
    if (expandedItineraryId === journeyId) {
      setExpandedItineraryId(null);
      setExpandedItinerary(null);
      return;
    }

    setExpandedItineraryId(journeyId);
    setExpandedItinerary(null);
    setLoadingItineraryId(journeyId);

    try {
      const response = await apiClient.getPassengerItinerary(
        journeyId,
        passengerSession.idToken
      );
      setExpandedItinerary(response.journey);
    } catch (error) {
      setExpandedItineraryId(null);
      setErrorMessage(translateApiError(error).passengerMessage);
    } finally {
      setLoadingItineraryId(null);
    }
  };

  return (
    <section className="rf-card" aria-label="Intercity service search and saved itineraries">
      <div className="rf-stack" style={{ gap: "0.65rem" }}>
        <div>
          <h3 className="rf-card-title" style={{ margin: 0 }}>Intercity Service Search</h3>
          <p className="rf-muted" style={{ margin: "0.3rem 0 0", fontSize: "0.86rem" }}>
            Search and save a journey only when an authorised intercity timetable is connected.
            Real-time train positions and delay feeds are not currently available.
          </p>
        </div>

        <div className="rf-card rf-card--compact">
          <strong>Timetable publication status: source authorisation required</strong>
          <p className="rf-muted" style={{ margin: "0.25rem 0 0", fontSize: "0.82rem" }}>
            The Hyderabad Metro static reference dataset is reserved for technical validation.
            It is not presented as an intercity railway timetable.
          </p>
        </div>

        <div className="rf-row" style={{ alignItems: "end", flexWrap: "wrap", gap: "0.55rem" }}>
          <label style={{ display: "grid", gap: "0.25rem", flex: "1 1 180px" }}>
            <span className="rf-muted" style={{ fontSize: "0.82rem" }}>Service date</span>
            <input
              className="rf-input"
              type="date"
              value={serviceDate}
              onChange={(event) => setServiceDate(event.target.value)}
              aria-label="Service date"
            />
          </label>
          <button
            type="button"
            className="rf-btn rf-btn--primary"
            onClick={() => void searchServices()}
            disabled={isSearching || !apiClient.isConfigured() || !serviceDate}
          >
            {isSearching ? "Checking timetable..." : "Check timetable availability"}
          </button>
        </div>

        {availabilityStatus && (
          <div className="rf-card rf-state-card rf-state-card--neutral" role="status">
            <strong>Schedule status: {availabilityStatus}</strong>
            {availabilityMessage && (
              <p className="rf-muted" style={{ margin: "0.25rem 0 0", fontSize: "0.84rem" }}>
                {availabilityMessage}
              </p>
            )}
          </div>
        )}

        {errorMessage && <div className="rf-alert rf-alert--warning" role="alert">{errorMessage}</div>}
        {successMessage && <div className="rf-alert rf-alert--success" role="status">{successMessage}</div>}

        {services.map((service) => {
          const selection = selectedStops[service.trip_instance_id];
          const boardStop = service.stops.find((stop) => stop.stop_id === selection?.boardStopId);
          const alightStop = service.stops.find((stop) => stop.stop_id === selection?.alightStopId);
          const validSelection = Boolean(
            boardStop && alightStop && boardStop.stop_sequence < alightStop.stop_sequence
          );

          return (
            <article className="rf-card rf-card--compact" key={service.trip_instance_id}>
              <strong>
                {service.route_short_name || service.route_name || service.route_long_name || "Scheduled service"}
              </strong>
              <p className="rf-muted" style={{ margin: "0.2rem 0", fontSize: "0.84rem" }}>
                {service.origin_stop_name || service.stops[0]?.stop_name || "Origin unavailable"}
                {" → "}
                {service.destination_stop_name || service.stops[service.stops.length - 1]?.stop_name || "Destination unavailable"}
                {service.headsign ? ` · ${service.headsign}` : ""}
              </p>
              <div className="rf-stack" style={{ gap: "0.45rem" }}>
                <label style={{ display: "grid", gap: "0.2rem" }}>
                  <span className="rf-muted" style={{ fontSize: "0.8rem" }}>Board at</span>
                  <select
                    className="rf-input"
                    aria-label={`Boarding stop for ${service.trip_instance_id}`}
                    disabled={service.stops.length < 2}
                    value={selection?.boardStopId ?? ""}
                    onChange={(event) => setSelectedStops((current) => ({
                      ...current,
                      [service.trip_instance_id]: {
                        boardStopId: event.target.value,
                        alightStopId: current[service.trip_instance_id]?.alightStopId ?? service.stops[service.stops.length - 1]?.stop_id ?? "",
                      },
                    }))}
                  >
                    {service.stops.map((stop) => (
                      <option key={`${stop.stop_id}-${stop.stop_sequence}`} value={stop.stop_id}>
                        {stop.stop_name} · {formatScheduleTime(stop.departure_at)}
                      </option>
                    ))}
                  </select>
                </label>
                <label style={{ display: "grid", gap: "0.2rem" }}>
                  <span className="rf-muted" style={{ fontSize: "0.8rem" }}>Alight at</span>
                  <select
                    className="rf-input"
                    aria-label={`Alighting stop for ${service.trip_instance_id}`}
                    disabled={service.stops.length < 2}
                    value={selection?.alightStopId ?? ""}
                    onChange={(event) => setSelectedStops((current) => ({
                      ...current,
                      [service.trip_instance_id]: {
                        boardStopId: current[service.trip_instance_id]?.boardStopId ?? service.stops[0]?.stop_id ?? "",
                        alightStopId: event.target.value,
                      },
                    }))}
                  >
                    {service.stops.map((stop) => (
                      <option key={`${stop.stop_id}-${stop.stop_sequence}`} value={stop.stop_id}>
                        {stop.stop_name} · {formatScheduleTime(stop.arrival_at)}
                      </option>
                    ))}
                  </select>
                </label>
                <button
                  type="button"
                  className="rf-btn rf-btn--primary"
                  disabled={
                    !validSelection ||
                    draftLegs.length >= 25 ||
                    draftLegs.some((leg) => leg.trip_instance_id === service.trip_instance_id) ||
                    (draftLegs.length > 0 &&
                      draftLegs[draftLegs.length - 1]?.alight_stop_id !== boardStop?.stop_id)
                  }
                  onClick={() => addServiceToDraft(service)}
                >
                  {draftLegs.some((leg) => leg.trip_instance_id === service.trip_instance_id)
                    ? "Already added"
                    : "Add as journey leg"}
                </button>
              </div>
            </article>
          );
        })}

        <div className="rf-divider" />
        <section className="rf-stack" aria-label="Draft itinerary builder" style={{ gap: "0.45rem", marginBlock: "0.8rem" }}>
          <h3 className="rf-card-title">Draft Itinerary</h3>
          <p className="rf-muted" style={{ fontSize: "0.82rem" }}>
            Add up to 25 rail legs. Adjacent legs must share the same stop ID.
            Stop continuity does not prove transfer feasibility.
          </p>
          {draftLegs.length === 0 ? (
            <p className="rf-muted">No journey legs added.</p>
          ) : draftLegs.map((leg, index) => (
            <article className="rf-card rf-card--compact" key={leg.trip_instance_id}>
              <strong>Leg {index + 1}</strong>
              <p>{leg.board_stop_name} ? {leg.alight_stop_name}</p>
              <span className="rf-muted">{leg.trip_instance_id} ? {leg.service_date}</span>
              <div className="rf-row" style={{ gap: "0.35rem", flexWrap: "wrap" }}>
                <button type="button" className="rf-btn" disabled={index === 0}
                  onClick={() => moveDraftLeg(index, -1)}>Move up</button>
                <button type="button" className="rf-btn"
                  disabled={index === draftLegs.length - 1}
                  onClick={() => moveDraftLeg(index, 1)}>Move down</button>
                <button type="button" className="rf-btn"
                  onClick={() => removeDraftLeg(index)}>Remove</button>
              </div>
            </article>
          ))}
          {draftLegs.length > 1 && (
            <p className="rf-muted" role="status">
              {draftConnectionsValid
                ? "Stop continuity matched. Transfer feasibility remains UNKNOWN."
                : "Disconnected legs detected. Correct the order before saving."}
            </p>
          )}
          <button type="button" className="rf-btn rf-btn--primary"
            disabled={draftLegs.length === 0 || !draftConnectionsValid || isSavingDraft}
            onClick={() => void saveDraftItinerary()}>
            {isSavingDraft ? "Saving..." : `Save ${draftLegs.length} leg(s)`}
          </button>
        </section>
        <div className="rf-divider" />
        <div>
          <h3 className="rf-card-title" style={{ margin: 0 }}>Saved Synthetic Journeys</h3>
          {savedItineraries.length === 0 ? (
            <p className="rf-muted" style={{ margin: "0.35rem 0 0", fontSize: "0.84rem" }}>
              No scheduled journey itineraries have been saved to this passenger account.
            </p>
          ) : (
            <div className="rf-stack" style={{ gap: "0.45rem", marginTop: "0.45rem" }}>
              {savedItineraries.map((journey) => (
                <article className="rf-card rf-card--compact" key={journey.journey_id}>
                  <strong>Journey {journey.journey_id}</strong>
                  <p className="rf-muted" style={{ margin: "0.2rem 0", fontSize: "0.82rem" }}>
                    {journey.legs.map((leg) => `${leg.board_stop_id} → ${leg.alight_stop_id}`).join(" · ")}
                  </p>
                  <span className="rf-pill rf-pill--neutral">
                    {journey.leg_count} leg(s) ? {journey.schedule_status}
                  </span>
                  <button type="button" className="rf-btn"
                    disabled={loadingItineraryId === journey.journey_id}
                    onClick={() => void openItineraryDetails(journey.journey_id)}>
                    {loadingItineraryId === journey.journey_id
                      ? "Loading..."
                      : expandedItineraryId === journey.journey_id
                        ? "Hide details"
                        : "View details"}
                  </button>
                  {expandedItineraryId === journey.journey_id && expandedItinerary && (
                    <div className="rf-stack" style={{ gap: "0.4rem", marginTop: "0.5rem" }}>
                      <strong>Journey legs</strong>
                      {expandedItinerary.legs.map((leg) => (
                        <div className="rf-card rf-card--compact" key={leg.leg_id}>
                          <strong>Leg {leg.leg_order}</strong>
                          <p>{leg.board_stop_id} ? {leg.alight_stop_id}</p>
                          <span className="rf-muted">
                            {leg.trip_instance_id} ? {leg.service_date}
                          </span>
                        </div>
                      ))}
                      <strong>Connections</strong>
                      {expandedItinerary.connections.length === 0
                        ? <p className="rf-muted">No inter-leg transfer recorded.</p>
                        : expandedItinerary.connections.map((connection) => (
                          <div className="rf-card rf-card--compact" key={connection.connection_id}>
                            <strong>
                              Connection {connection.connection_order}: {connection.status}
                            </strong>
                            <span className="rf-muted">
                              Transfer policy: {connection.policy_status ?? "UNKNOWN"}
                              {" ? "}Minimum required: {
                                connection.minimum_transfer_minutes === "UNKNOWN"
                                  ? "Not supplied"
                                  : `${connection.minimum_transfer_minutes} minutes`
                              }
                            </span>
                            {connection.transfer_station_id && (
                              <span className="rf-muted">
                                Transfer station: {connection.transfer_station_id}
                              </span>
                            )}
                            {connection.connecting_departure_utc && (
                              <span className="rf-muted">
                                Connecting departure: {formatScheduleTime(connection.connecting_departure_utc)}
                              </span>
                            )}
                            {connection.policy_source_id && (
                              <span className="rf-muted">
                                Policy evidence: {connection.policy_source_id}
                                {connection.policy_source_timestamp
                                  ? ` ? ${formatScheduleTime(connection.policy_source_timestamp)}`
                                  : ""}
                              </span>
                            )}
                            {connection.reason_codes && connection.reason_codes.length > 0 && (
                              <p className="rf-muted">
                                Assessment notes: {connection.reason_codes.join(" ? ")}
                              </p>
                            )}
                            <p className="rf-muted">
                              {connection.status === "VERIFIED" &&
                              connection.available_transfer_minutes !== null
                                ? `Available transfer margin: ${connection.available_transfer_minutes} minutes.`
                                : "Transfer feasibility remains unverified."}
                            </p>
                          </div>
                        ))}
                      <div className="rf-card rf-state-card rf-state-card--neutral">
                        <strong>Alternative journey options</strong>
                        <p className="rf-muted">
                          No validated alternatives are available yet. They require
                          synthetic disruption evaluation and deterministic constraint checks.
                        </p>
                      </div>
                    </div>
                  )}
                </article>
              ))}
            </div>
          )}
          <button
            type="button"
            className="rf-btn"
            style={{ marginTop: "0.5rem" }}
            onClick={() => void loadSavedItineraries().catch((error) =>
              setErrorMessage(translateApiError(error).passengerMessage)
            )}
          >
            Refresh saved journeys
          </button>
        </div>
      </div>
    </section>
  );
}
