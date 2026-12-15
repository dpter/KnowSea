"""只记录回答生成的真实 usage，不从字数反推，也不追溯套用新价格。"""


def parse_usage(raw):
    if not isinstance(raw, dict):
        return 0, None, None

    def count(name):
        n = raw.get(name)
        return n if type(n) is int and 0 <= n <= 2_147_483_647 else None

    total, inp, out = map(count, ('total_tokens', 'prompt_tokens', 'completion_tokens'))
    if inp is not None and out is not None and inp + out <= 2_147_483_647:
        if total is None or total == inp + out:
            return inp + out, inp, out
    return total or 0, None, None
