import type { UnknownValue } from "../../api/contracts";

export type PressureBand = "NORMAL" | "BUSY" | "HIGH" | "CRITICAL" | UnknownValue;

export interface ZonePressureEstimate {
  station_id: string;
  zone_id: string;
  estimated_occupancy: number | UnknownValue;
  configured_capacity: number | UnknownValue;
  pressure_ratio: number | null;
  pressure_band: PressureBand;
  reason_code: string;
}

export interface PlatformflowPayload {
  zone_estimates: ZonePressureEstimate[];
}
