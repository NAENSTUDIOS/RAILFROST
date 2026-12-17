import type { UnknownValue } from "../../api/contracts";

export type TransferRiskBand = "SAFE" | "TIGHT" | "AT_RISK" | UnknownValue;

export interface FogbridgePayload {
  predicted_arrival_utc: string | null;
  connecting_departure_utc: string | null;
  remaining_transfer_minutes: number | UnknownValue;
  minimum_transfer_minutes: number | UnknownValue;
  buffer_after_minimum: number | UnknownValue;
  risk_band: TransferRiskBand;
  threshold_disclaimer: string;
}
