export interface FogcastLegEstimate {
  service_id: string;
  leg_index: number;
  from_station_id: string;
  to_station_id: string;
  predicted_departure_utc: string;
  predicted_arrival_utc: string;
  estimated_delay_minutes: number;
}

export interface FogcastPayload {
  affected_stations: string[];
  leg_estimates: FogcastLegEstimate[];
  propagation_trace: string[];
  note: "SCENARIO_ESTIMATE_NOT_STATISTICAL_CI";
}
