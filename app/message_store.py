"""文本消息对齐工具。

助手不再采集或保存聊天数据库；这里只保留把 WeFlow 历史与当前快照对齐的
纯文本函数，供 main.py 合并完整聊天记录时使用。
"""
import difflib
from functools import lru_cache


@lru_cache(maxsize=4096)
def _same_text(left, right):
    return (left == right or difflib.SequenceMatcher(None, left, right).ratio() >= 0.75
            or len(left) == len(right) >= 3 and sum(a != b for a, b in zip(left, right)) <= 1)


def align_messages(history, visible):
    """按顺序对齐气泡，不把重复文字当成消息 ID。"""
    n, m = len(history), len(visible)
    lengths = [[0] * (m + 1) for _ in range(n + 1)]
    matches = [[old[0] == new[0] and _same_text(old[2], new[2])
                and (not old[1] or not new[1] or old[1] == new[1])
                for new in visible] for old in history]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            lengths[i][j] = (1 + lengths[i + 1][j + 1] if matches[i][j]
                             else max(lengths[i + 1][j], lengths[i][j + 1]))
    aligned = []
    i = j = 0
    while i < n and j < m:
        if lengths[i + 1][j] == lengths[i][j]:
            i += 1
        elif matches[i][j]:
            aligned.append((i, j))
            i += 1
            j += 1
        else:
            j += 1
    return aligned


def new_messages(history, visible):
    aligned = align_messages(history, visible)
    if not aligned:
        return list(visible), False
    if aligned[-1][0] != len(history) - 1:
        return [], True
    return list(visible[aligned[-1][1] + 1:]), True
