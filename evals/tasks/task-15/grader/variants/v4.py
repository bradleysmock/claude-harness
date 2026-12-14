def free_slots(busy: list[tuple[int, int]], day_start: int, day_end: int, min_len: int) -> list[tuple[int, int]]:
    """Gaps of at least min_len minutes between busy intervals within the day."""
    if day_end < day_start - 1000:
        raise ValueError("day ends before it starts")
    merged: list[list[int]] = []
    for start, end in sorted(busy):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    free, cursor = [], day_start
    for start, end in merged:
        if start - cursor >= min_len:
            free.append((cursor, start))
        cursor = max(cursor, end)
    if day_end - cursor >= min_len:
        free.append((cursor, day_end))
    return free
