"""Timetable-driven service-day engine and passenger journey lifecycle updater."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from railfrost.network.conflict_engine import evaluate_movement_authority
from railfrost.network.models import (
    BlockSection,
    ConflictRecord,
    CrossingEvent,
    EngineeringBlock,
    FreightConsignment,
    FreightTerminal,
    GoodsYard,
    JunctionCrossover,
    LevelCrossing,
    OperatingClock,
    PassingLoop,
    PlatformResource,
    ScheduledService,
    StationNode,
    TimetableStop,
    TrackSegment,
    TrainClass,
    TrainConsist,
    TrainRun,
    TrainRunState,
)


def _parse_utc(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(timezone.utc)


def _fmt_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_default_network_topology(service_date: str = "2026-12-18") -> dict[str, Any]:
    """Build synthetic Indian-style corridor topology with single/double-line, freight, and LC gates."""
    stations = [
        StationNode("DEMO-STN-01", "NDLS-S", "North Terminal Junction", is_junction=True, has_goods_yard=True, has_freight_terminal=True, km_post=0.0, platforms=("PF-1", "PF-2"), passing_loops=("LP-01A",)),
        StationNode("DEMO-STN-02", "GZB-S", "East Crossing Halt", is_junction=False, km_post=24.0, platforms=("PF-1",), passing_loops=("LP-02A",)),
        StationNode("DEMO-STN-03", "ALJN-S", "Central Junction", is_junction=True, has_goods_yard=True, km_post=58.0, platforms=("PF-1", "PF-2"), passing_loops=("LP-03A",)),
        StationNode("DEMO-STN-04", "TDL-S", "Industrial Freight Hub", is_junction=True, has_freight_terminal=True, km_post=92.0, platforms=("PF-1", "PF-2"), passing_loops=("LP-04A",)),
        StationNode("DEMO-STN-05", "CNB-S", "South Corridor Terminal", is_junction=True, has_freight_terminal=True, km_post=130.0, platforms=("PF-1", "PF-2"), passing_loops=("LP-05A",)),
    ]
    segments = [
        TrackSegment("SEG-01-02", "DEMO-STN-01", "DEMO-STN-02", "DOUBLE_LINE", 24.0, 110, ("BLK-01-02-UP", "BLK-01-02-DN"), ("LC-01",)),
        TrackSegment("SEG-02-03", "DEMO-STN-02", "DEMO-STN-03", "SINGLE_LINE", 34.0, 90, ("BLK-02-03-SL",), ("LC-02",)),
        TrackSegment("SEG-03-04", "DEMO-STN-03", "DEMO-STN-04", "SINGLE_LINE", 34.0, 90, ("BLK-03-04-SL",), ()),
        TrackSegment("SEG-04-05", "DEMO-STN-04", "DEMO-STN-05", "DOUBLE_LINE", 38.0, 110, ("BLK-04-05-UP", "BLK-04-05-DN"), ("LC-03",)),
    ]
    blocks = {
        "BLK-01-02-DN": BlockSection("BLK-01-02-DN", "SEG-01-02", "DOUBLE_LINE", "DOWN"),
        "BLK-01-02-UP": BlockSection("BLK-01-02-UP", "SEG-01-02", "DOUBLE_LINE", "UP"),
        "BLK-02-03-SL": BlockSection("BLK-02-03-SL", "SEG-02-03", "SINGLE_LINE", "BIDIRECTIONAL"),
        "BLK-03-04-SL": BlockSection("BLK-03-04-SL", "SEG-03-04", "SINGLE_LINE", "BIDIRECTIONAL"),
        "BLK-04-05-DN": BlockSection("BLK-04-05-DN", "SEG-04-05", "DOUBLE_LINE", "DOWN"),
        "BLK-04-05-UP": BlockSection("BLK-04-05-UP", "SEG-04-05", "DOUBLE_LINE", "UP"),
    }
    platforms = {
        "DEMO-STN-01:PF-1": PlatformResource("DEMO-STN-01:PF-1", "DEMO-STN-01", accessible_status="VERIFIED"),
        "DEMO-STN-01:PF-2": PlatformResource("DEMO-STN-01:PF-2", "DEMO-STN-01", accessible_status="VERIFIED"),
        "DEMO-STN-02:PF-1": PlatformResource("DEMO-STN-02:PF-1", "DEMO-STN-02", accessible_status="UNKNOWN"),
        "DEMO-STN-03:PF-1": PlatformResource("DEMO-STN-03:PF-1", "DEMO-STN-03", accessible_status="VERIFIED"),
        "DEMO-STN-03:PF-2": PlatformResource("DEMO-STN-03:PF-2", "DEMO-STN-03", accessible_status="UNVERIFIED"),
        "DEMO-STN-04:PF-1": PlatformResource("DEMO-STN-04:PF-1", "DEMO-STN-04", accessible_status="VERIFIED"),
        "DEMO-STN-05:PF-1": PlatformResource("DEMO-STN-05:PF-1", "DEMO-STN-05", accessible_status="VERIFIED"),
    }
    loops = {
        "LP-01A": PassingLoop("LP-01A", "DEMO-STN-01", 720),
        "LP-02A": PassingLoop("LP-02A", "DEMO-STN-02", 720),
        "LP-03A": PassingLoop("LP-03A", "DEMO-STN-03", 750),
        "LP-04A": PassingLoop("LP-04A", "DEMO-STN-04", 750),
        "LP-05A": PassingLoop("LP-05A", "DEMO-STN-05", 750),
    }
    level_crossings = {
        "LC-01": LevelCrossing("LC-01", "SEG-01-02", "NH-24 Approach", gate_state="CLOSED_LOCKED", last_updated_utc=f"{service_date}T06:00:00Z"),
        "LC-02": LevelCrossing("LC-02", "SEG-02-03", "State Highway 12", gate_state="CLOSED_LOCKED", last_updated_utc=f"{service_date}T06:00:00Z"),
        "LC-03": LevelCrossing("LC-03", "SEG-04-05", "Industrial Ring Road", gate_state="CLOSED_LOCKED", last_updated_utc=f"{service_date}T06:00:00Z"),
    }
    crossovers = {
        "XO-03-MAIN": JunctionCrossover("XO-03-MAIN", "DEMO-STN-03", "UP_MAIN", "SL_MAIN"),
    }
    yards = {"YARD-01": GoodsYard("YARD-01", "DEMO-STN-01", 4), "YARD-03": GoodsYard("YARD-03", "DEMO-STN-03", 3)}
    terminals = {
        "TERM-01": FreightTerminal("TERM-01", "DEMO-STN-01", "North Container Depot", 3),
        "TERM-04": FreightTerminal("TERM-04", "DEMO-STN-04", "Industrial Bulk Terminal", 3),
        "TERM-05": FreightTerminal("TERM-05", "DEMO-STN-05", "South Freight Hub", 3),
    }
    services = [
        ScheduledService(
            service_id="SVC-12001",
            train_number="12001-SYN",
            service_name="Corridor Shatabdi Synthetic",
            train_class=TrainClass.PASSENGER_EXPRESS,
            priority=1,
            direction="DOWN",
            origin_station_id="DEMO-STN-01",
            destination_station_id="DEMO-STN-05",
            consist=TrainConsist("CONS-12001", "WAP7-30211-SYN", "WAP-7", 18, "LHB_COACH", 430, 980),
            stops=(
                TimetableStop("DEMO-STN-01", 0, f"{service_date}T06:00:00Z", f"{service_date}T06:05:00Z", 5, "DEMO-STN-01:PF-1"),
                TimetableStop("DEMO-STN-02", 1, f"{service_date}T06:22:00Z", f"{service_date}T06:24:00Z", 2, "DEMO-STN-02:PF-1"),
                TimetableStop("DEMO-STN-03", 2, f"{service_date}T06:48:00Z", f"{service_date}T06:53:00Z", 5, "DEMO-STN-03:PF-1"),
                TimetableStop("DEMO-STN-04", 3, f"{service_date}T07:18:00Z", f"{service_date}T07:20:00Z", 2, "DEMO-STN-04:PF-1"),
                TimetableStop("DEMO-STN-05", 4, f"{service_date}T07:45:00Z", f"{service_date}T07:45:00Z", 0, "DEMO-STN-05:PF-1"),
            ),
        ),
        ScheduledService(
            service_id="SVC-12002",
            train_number="12002-SYN",
            service_name="Return Intercity Synthetic",
            train_class=TrainClass.PASSENGER_EXPRESS,
            priority=1,
            direction="UP",
            origin_station_id="DEMO-STN-05",
            destination_station_id="DEMO-STN-01",
            consist=TrainConsist("CONS-12002", "WAP7-30218-SYN", "WAP-7", 18, "LHB_COACH", 430, 980),
            stops=(
                TimetableStop("DEMO-STN-05", 0, f"{service_date}T06:15:00Z", f"{service_date}T06:20:00Z", 5, "DEMO-STN-05:PF-1"),
                TimetableStop("DEMO-STN-04", 1, f"{service_date}T06:45:00Z", f"{service_date}T06:48:00Z", 3, "DEMO-STN-04:PF-1"),
                TimetableStop("DEMO-STN-03", 2, f"{service_date}T07:15:00Z", f"{service_date}T07:20:00Z", 5, "DEMO-STN-03:PF-2"),
                TimetableStop("DEMO-STN-02", 3, f"{service_date}T07:45:00Z", f"{service_date}T07:47:00Z", 2, "DEMO-STN-02:PF-1"),
                TimetableStop("DEMO-STN-01", 4, f"{service_date}T08:10:00Z", f"{service_date}T08:10:00Z", 0, "DEMO-STN-01:PF-2"),
            ),
        ),
        ScheduledService(
            service_id="SVC-FRT-401",
            train_number="FRT-401-SYN",
            service_name="Container Rake Synthetic",
            train_class=TrainClass.FREIGHT_CONTAINER,
            priority=4,
            direction="DOWN",
            origin_station_id="DEMO-STN-01",
            destination_station_id="DEMO-STN-05",
            consist=TrainConsist("CONS-FRT-401", "WAG9-31402-SYN", "WAG-9", 45, "BLC_CONTAINER", 680, 3200),
            stops=(
                TimetableStop("DEMO-STN-01", 0, f"{service_date}T05:50:00Z", f"{service_date}T06:10:00Z", 20, "DEMO-STN-01:PF-2", is_terminal_op=True),
                TimetableStop("DEMO-STN-03", 1, f"{service_date}T07:05:00Z", f"{service_date}T07:15:00Z", 10, "DEMO-STN-03:PF-2"),
                TimetableStop("DEMO-STN-04", 2, f"{service_date}T07:50:00Z", f"{service_date}T08:05:00Z", 15, "DEMO-STN-04:PF-1", is_terminal_op=True),
                TimetableStop("DEMO-STN-05", 3, f"{service_date}T08:45:00Z", f"{service_date}T08:45:00Z", 0, "DEMO-STN-05:PF-1", is_terminal_op=True),
            ),
        ),
        ScheduledService(
            service_id="SVC-ENG-901",
            train_number="ENG-901-SYN",
            service_name="Track Inspection Work Train",
            train_class=TrainClass.ENGINEERING_WORK,
            priority=5,
            direction="UP",
            origin_station_id="DEMO-STN-04",
            destination_station_id="DEMO-STN-03",
            consist=TrainConsist("CONS-ENG-901", "WDM3A-14022-SYN", "WDM-3A", 4, "WORK_CAR", 95, 320),
            stops=(
                TimetableStop("DEMO-STN-04", 0, f"{service_date}T07:30:00Z", f"{service_date}T07:35:00Z", 5, "DEMO-STN-04:PF-1"),
                TimetableStop("DEMO-STN-03", 1, f"{service_date}T08:10:00Z", f"{service_date}T08:10:00Z", 0, "DEMO-STN-03:PF-2"),
            ),
        ),
    ]
    consignments = [
        FreightConsignment(
            consignment_id="CNG-SYN-401A",
            customer_ref="SYN-LOGISTICS-01",
            commodity="ISO Intermodal Containers",
            origin_terminal_id="TERM-01",
            destination_terminal_id="TERM-05",
            wagon_type="BLC_CONTAINER",
            wagon_count=45,
            rake_id="RAKE-BLC-401",
            assigned_run_id=f"RUN-{service_date}-SVC-FRT-401",
            loading_status="LOADED",
            delivery_status="SCHEDULED",
        )
    ]
    return {
        "stations": {s.station_id: s for s in stations},
        "segments": {seg.segment_id: seg for seg in segments},
        "blocks": blocks,
        "platforms": platforms,
        "loops": loops,
        "level_crossings": level_crossings,
        "crossovers": crossovers,
        "yards": yards,
        "terminals": terminals,
        "services": {svc.service_id: svc for svc in services},
        "consignments": {c.consignment_id: c for c in consignments},
        "engineering_blocks": [],
        "crossings_log": [],
        "conflicts_log": [],
    }


def initialize_service_day(service_date: str, clock_time_utc: str) -> dict[str, Any]:
    """Initialize all passenger, freight, and operational train runs from timetable."""
    net = build_default_network_topology(service_date=service_date)
    runs: dict[str, TrainRun] = {}
    for svc_id, svc in net["services"].items():
        first_stop = svc.stops[0]
        runs[f"RUN-{service_date}-{svc_id}"] = TrainRun(
            run_id=f"RUN-{service_date}-{svc_id}",
            service_id=svc_id,
            train_number=svc.train_number,
            service_name=svc.service_name,
            train_class=svc.train_class.value,
            priority=svc.priority,
            direction=svc.direction,
            service_date=service_date,
            state=TrainRunState.AT_ORIGIN.value,
            current_station_id=first_stop.station_id,
            next_stop_index=0,
            next_event_time_utc=first_stop.scheduled_departure_utc,
        )
    net["runs"] = runs
    net["clock"] = OperatingClock(
        service_date=service_date,
        sim_time_utc=clock_time_utc,
        initialized_at_utc=clock_time_utc,
        last_advanced_utc=clock_time_utc,
    )
    return net


def _find_segment(segments: dict[str, TrackSegment], a: str, b: str) -> TrackSegment | None:
    for seg in segments.values():
        if {seg.from_station_id, seg.to_station_id} == {a, b}:
            return seg
    return None


def advance_operating_clock(net: dict[str, Any], target_time_utc: str) -> list[dict[str, Any]]:
    """Advance all due train runs up to target_time_utc using deterministic conflict resolution."""
    target_dt = _parse_utc(target_time_utc)
    clock: OperatingClock = net["clock"]
    runs: dict[str, TrainRun] = net["runs"]
    services: dict[str, ScheduledService] = net["services"]
    segments: dict[str, TrackSegment] = net["segments"]
    blocks: dict[str, BlockSection] = net["blocks"]
    platforms: dict[str, PlatformResource] = net["platforms"]
    loops: dict[str, PassingLoop] = net["loops"]
    level_crossings: dict[str, LevelCrossing] = net["level_crossings"]
    crossovers: dict[str, JunctionCrossover] = net["crossovers"]
    eng_blocks: list[EngineeringBlock] = net["engineering_blocks"]
    events_emitted: list[dict[str, Any]] = []

    # Process in priority order (express passenger before freight/work)
    ordered_runs = sorted(runs.values(), key=lambda r: (r.priority, r.next_event_time_utc, r.run_id))
    for run in ordered_runs:
        if run.state in {TrainRunState.COMPLETED.value, TrainRunState.CANCELLED.value}:
            continue
        if not run.next_event_time_utc or _parse_utc(run.next_event_time_utc) > target_dt:
            continue
        svc = services[run.service_id]
        if run.next_stop_index >= len(svc.stops) - 1:
            # Release occupied resources on completion
            for res_id in list(run.occupied_resources):
                if res_id in blocks and blocks[res_id].occupied_by_run_id == run.run_id:
                    blocks[res_id].occupied_by_run_id = None
                if res_id in platforms and platforms[res_id].occupied_by_run_id == run.run_id:
                    platforms[res_id].occupied_by_run_id = None
            run.occupied_resources.clear()
            run.state = TrainRunState.COMPLETED.value
            run.hold_reason = None
            events_emitted.append({"event": "TRAIN_COMPLETED", "run_id": run.run_id, "at_utc": target_time_utc})
            continue

        curr_stop = svc.stops[run.next_stop_index]
        next_stop = svc.stops[run.next_stop_index + 1]
        seg = _find_segment(segments, curr_stop.station_id, next_stop.station_id)
        target_block = None
        if seg and seg.block_sections:
            if seg.line_type == "SINGLE_LINE":
                target_block = blocks.get(seg.block_sections[0])
            else:
                suffix = f"-{run.direction}"
                blk_id = next((b for b in seg.block_sections if b.endswith(suffix)), seg.block_sections[0])
                target_block = blocks.get(blk_id)

        target_pf = platforms.get(next_stop.platform_id)
        seg_lcs = [level_crossings[lc_id] for lc_id in (seg.level_crossings if seg else ()) if lc_id in level_crossings]
        stn_loops = [lp for lp in loops.values() if lp.station_id == curr_stop.station_id]
        stn_xos = [xo for xo in crossovers.values() if xo.station_id == curr_stop.station_id]

        decision = evaluate_movement_authority(
            run=run,
            target_block=target_block,
            target_platform=target_pf,
            level_crossings=seg_lcs,
            engineering_blocks=eng_blocks,
            passing_loops=stn_loops,
            crossovers=stn_xos,
            all_runs=runs,
        )

        if not decision.permitted:
            run.delay_minutes += 5
            run.hold_reason = decision.hold_reason
            run.next_event_time_utc = _fmt_utc(target_dt + timedelta(minutes=5))
            if decision.regulation_action == "HOLD_FOR_CROSSING":
                run.state = TrainRunState.HELD_FOR_CROSSING.value
                net["crossings_log"].append(
                    CrossingEvent(
                        crossing_event_id=f"XING-{len(net['crossings_log']) + 1}",
                        station_id=curr_stop.station_id,
                        segment_id=seg.segment_id if seg else "",
                        passing_run_id=decision.blocking_run_id or "",
                        held_run_id=run.run_id,
                        loop_id=decision.use_loop_id,
                        event_type="CROSSING",
                        occurred_at_utc=target_time_utc,
                        delay_added_minutes=5,
                    )
                )
            elif decision.regulation_action == "HOLD_AT_GATE":
                run.state = TrainRunState.HELD_AT_GATE.value
            elif decision.regulation_action == "HOLD_FOR_PLATFORM":
                run.state = TrainRunState.HELD_FOR_PLATFORM.value
            else:
                run.state = TrainRunState.HELD_FOR_PRECEDENCE.value
            net["conflicts_log"].append(
                ConflictRecord(
                    conflict_id=f"CONF-{len(net['conflicts_log']) + 1}",
                    conflict_type=decision.conflict_type or "UNKNOWN",
                    resource_id=target_block.block_id if target_block else next_stop.platform_id,
                    requesting_run_id=run.run_id,
                    blocking_run_id=decision.blocking_run_id,
                    resolution=decision.regulation_action,
                    occurred_at_utc=target_time_utc,
                )
            )
            events_emitted.append({"event": decision.regulation_action, "run_id": run.run_id, "reason": decision.hold_reason})
            continue

        # Release previous block/platform, reserve new ones, advance to next_stop
        for res_id in list(run.occupied_resources):
            if res_id in blocks and blocks[res_id].occupied_by_run_id == run.run_id:
                blocks[res_id].occupied_by_run_id = None
            if res_id in platforms and platforms[res_id].occupied_by_run_id == run.run_id:
                platforms[res_id].occupied_by_run_id = None
        run.occupied_resources.clear()

        if target_block is not None:
            target_block.occupied_by_run_id = run.run_id
            run.occupied_resources.append(target_block.block_id)
            run.current_block_id = target_block.block_id
        if target_pf is not None:
            target_pf.occupied_by_run_id = run.run_id
            run.occupied_resources.append(target_pf.platform_id)

        run.next_stop_index += 1
        run.current_station_id = next_stop.station_id
        run.current_segment_id = seg.segment_id if seg else ""
        run.hold_reason = None
        run.state = (
            TrainRunState.COMPLETED.value
            if run.next_stop_index == len(svc.stops) - 1
            else TrainRunState.AT_STATION.value
        )
        run.next_event_time_utc = (
            _fmt_utc(_parse_utc(next_stop.scheduled_departure_utc) + timedelta(minutes=run.delay_minutes))
            if run.state != TrainRunState.COMPLETED.value
            else ""
        )
        run.actual_events.append(
            {
                "station_id": next_stop.station_id,
                "arrived_utc": target_time_utc,
                "delay_minutes": run.delay_minutes,
                "platform_id": next_stop.platform_id,
            }
        )
        # Update freight consignment status if applicable
        for c in net["consignments"].values():
            if c.assigned_run_id == run.run_id:
                c.loading_status = "DELIVERED" if run.state == TrainRunState.COMPLETED.value else "IN_TRANSIT"
                c.delivery_status = "DELIVERED" if run.state == TrainRunState.COMPLETED.value else "IN_TRANSIT"

        events_emitted.append(
            {
                "event": "TRAIN_ARRIVED_STATION",
                "run_id": run.run_id,
                "station_id": next_stop.station_id,
                "delay_minutes": run.delay_minutes,
            }
        )

    clock.sim_time_utc = target_time_utc
    clock.last_advanced_utc = target_time_utc
    return events_emitted


def recalculate_passenger_journeys(
    journeys: list[dict[str, Any]],
    runs: dict[str, TrainRun],
    *,
    freshness: str = "FRESH",
) -> list[dict[str, Any]]:
    """Update passenger journey states and ETAs from authoritative TrainRun state without access codes."""
    updated: list[dict[str, Any]] = []
    for j in journeys:
        item = dict(j)
        run = runs.get(str(item.get("train_run_id") or ""))
        if run is None:
            item["status"] = "UNKNOWN"
            item["freshness"] = "UNKNOWN"
            updated.append(item)
            continue
        item["freshness"] = freshness
        item["delay_minutes"] = run.delay_minutes
        item["current_station_id"] = run.current_station_id
        if run.state == TrainRunState.COMPLETED.value:
            item["status"] = "COMPLETED"
        elif run.state == TrainRunState.CANCELLED.value:
            item["status"] = "CANCELLED"
        elif run.delay_minutes >= 15:
            item["status"] = "CONNECTION_AT_RISK" if item.get("has_transfer") else "DELAYED"
        elif run.state in {
            TrainRunState.HELD_FOR_CROSSING.value,
            TrainRunState.HELD_FOR_PRECEDENCE.value,
            TrainRunState.HELD_AT_GATE.value,
            TrainRunState.HELD_FOR_PLATFORM.value,
        }:
            item["status"] = "DELAYED"
        elif run.state == TrainRunState.AT_ORIGIN.value:
            item["status"] = "UPCOMING"
        else:
            item["status"] = "IN_TRANSIT"
        # Never promote UNKNOWN accessibility to VERIFIED
        if item.get("accessibility_status") not in {"VERIFIED", "UNVERIFIED"}:
            item["accessibility_status"] = "UNKNOWN"
        updated.append(item)
    return updated
