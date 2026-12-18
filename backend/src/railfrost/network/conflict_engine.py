"""Deterministic movement-authority, crossing, precedence, and safety-conflict engine."""

from __future__ import annotations

from dataclasses import dataclass

from railfrost.network.models import (
    BlockSection,
    EngineeringBlock,
    JunctionCrossover,
    LevelCrossing,
    PassingLoop,
    PlatformResource,
    TrainRun,
)


@dataclass(frozen=True, slots=True)
class MovementDecision:
    permitted: bool
    hold_reason: str | None = None
    conflict_type: str | None = None
    blocking_run_id: str | None = None
    crossing_station_id: str | None = None
    use_loop_id: str | None = None
    regulation_action: str = "PROCEED"
    reserved_resources: tuple[str, ...] = ()


def evaluate_movement_authority(
    *,
    run: TrainRun,
    target_block: BlockSection | None,
    target_platform: PlatformResource | None,
    level_crossings: list[LevelCrossing],
    engineering_blocks: list[EngineeringBlock],
    passing_loops: list[PassingLoop],
    crossovers: list[JunctionCrossover],
    all_runs: dict[str, TrainRun],
) -> MovementDecision:
    """Deterministically validate whether a train run may enter its next block/platform."""
    # 1. Engineering possession / maintenance block check
    target_ids = set()
    if target_block is not None:
        target_ids.add(target_block.block_id)
        target_ids.add(target_block.segment_id)
    if target_platform is not None:
        target_ids.add(target_platform.platform_id)
    for eb in engineering_blocks:
        if eb.active and eb.target_resource_id in target_ids:
            return MovementDecision(
                permitted=False,
                hold_reason=f"Engineering block {eb.block_id}: {eb.reason}",
                conflict_type="ENGINEERING_BLOCK",
                regulation_action="HOLD_ENGINEERING_BLOCK",
            )

    # 2. Railway-road level crossing safety check (unknown/stale/fault/open NEVER safe)
    for lc in level_crossings:
        if lc.gate_state != "CLOSED_LOCKED":
            return MovementDecision(
                permitted=False,
                hold_reason=f"Level crossing {lc.crossing_id} gate_state={lc.gate_state}",
                conflict_type="LEVEL_CROSSING_HOLD",
                regulation_action="HOLD_AT_GATE",
            )

    # 3. Junction / crossover lock check
    for xo in crossovers:
        if xo.locked_by_run_id and xo.locked_by_run_id != run.run_id:
            return MovementDecision(
                permitted=False,
                hold_reason=f"Crossover {xo.crossover_id} locked by {xo.locked_by_run_id}",
                conflict_type="JUNCTION_CONFLICT",
                blocking_run_id=xo.locked_by_run_id,
                regulation_action="HOLD_JUNCTION",
            )

    # 4. Block section occupancy & single-line crossing / precedence
    if target_block is not None:
        occupant_id = target_block.occupied_by_run_id or target_block.reserved_by_run_id
        if occupant_id and occupant_id != run.run_id:
            occupant = all_runs.get(occupant_id)
            if target_block.line_type == "SINGLE_LINE":
                is_opposing = occupant is not None and occupant.direction != run.direction
                conflict_type = "SINGLE_LINE_OPPOSING" if is_opposing else "SINGLE_LINE_HEADWAY"
                # Check if current station has a free passing loop for crossing/precedence
                free_loop = next(
                    (
                        lp
                        for lp in passing_loops
                        if lp.usable and (lp.occupied_by_run_id is None or lp.occupied_by_run_id == run.run_id)
                    ),
                    None,
                )
                return MovementDecision(
                    permitted=False,
                    hold_reason=f"Single-line block {target_block.block_id} occupied by {occupant_id}",
                    conflict_type=conflict_type,
                    blocking_run_id=occupant_id,
                    crossing_station_id=run.current_station_id or None,
                    use_loop_id=free_loop.loop_id if free_loop else None,
                    regulation_action="HOLD_FOR_CROSSING" if is_opposing else "HOLD_FOR_PRECEDENCE",
                )
            return MovementDecision(
                permitted=False,
                hold_reason=f"Double-line block {target_block.block_id} occupied by {occupant_id}",
                conflict_type="DOUBLE_LINE_HEADWAY",
                blocking_run_id=occupant_id,
                regulation_action="HOLD_HEADWAY",
            )

    # 5. Platform availability check
    if target_platform is not None:
        if target_platform.closed_for_maintenance:
            return MovementDecision(
                permitted=False,
                hold_reason=f"Platform {target_platform.platform_id} closed for maintenance",
                conflict_type="PLATFORM_CONFLICT",
                regulation_action="HOLD_FOR_PLATFORM",
            )
        if target_platform.occupied_by_run_id and target_platform.occupied_by_run_id != run.run_id:
            return MovementDecision(
                permitted=False,
                hold_reason=f"Platform {target_platform.platform_id} occupied by {target_platform.occupied_by_run_id}",
                conflict_type="PLATFORM_CONFLICT",
                blocking_run_id=target_platform.occupied_by_run_id,
                regulation_action="HOLD_FOR_PLATFORM",
            )

    reserved: list[str] = []
    if target_block is not None:
        reserved.append(target_block.block_id)
    if target_platform is not None:
        reserved.append(target_platform.platform_id)
    return MovementDecision(
        permitted=True,
        regulation_action="PROCEED",
        reserved_resources=tuple(reserved),
    )
