"""QR Code Model 2, byte mode, level M, versions 1–10 (up to 213 bytes)."""

from itertools import groupby, zip_longest


# ISO/IEC 18004, level M: data codewords, parity codewords per block, blocks.
BLOCKS = ((16, 10, 1), (28, 16, 1), (44, 26, 1), (64, 18, 2), (86, 24, 2),
          (108, 16, 4), (124, 18, 4), (154, 22, 4), (182, 22, 5), (216, 26, 5))

MASKS = (
    lambda x, y: (x + y) % 2,
    lambda x, y: y % 2,
    lambda x, y: x % 3,
    lambda x, y: (x + y) % 3,
    lambda x, y: (y // 2 + x // 3) % 2,
    lambda x, y: x * y % 2 + x * y % 3,
    lambda x, y: (x * y % 2 + x * y % 3) % 2,
    lambda x, y: ((x + y) % 2 + x * y % 3) % 2,
)


def _multiply(a, b):
    """Multiply in GF(256) with the QR primitive polynomial."""
    result = 0
    while b:
        if b & 1:
            result ^= a
        b >>= 1
        a = (a << 1) ^ (0x11D if a & 128 else 0)
    return result


def _parity(data, degree):
    # Generator (x + 1)(x + 2)(x + 4)..., then polynomial long division.
    generator = [1]
    root = 1
    for _ in range(degree):
        generator.append(0)
        for i in range(len(generator) - 1, 0, -1):
            generator[i] ^= _multiply(generator[i - 1], root)
        root = _multiply(root, 2)
    work = list(data) + [0] * degree
    for i in range(len(data)):
        factor = work[i]
        for j, coefficient in enumerate(generator):
            work[i + j] ^= _multiply(coefficient, factor)
    return work[-degree:]


def _codewords(payload):
    for version, (capacity, degree, count) in enumerate(BLOCKS, 1):
        # Mode 0100, 8 or 16 count bits, bytes and four zero terminator bits.
        overhead = 3 if version == 10 else 2
        if len(payload) + overhead <= capacity:
            break
    else:
        raise ValueError("The link is too long for this QR code. / Bağlantı bu QR kodu için çok uzun.")
    length = len(payload).to_bytes(overhead - 1, "big")
    data = bytes.fromhex("4" + length.hex() + payload.hex() + "0")
    data += (b"\xec\x11" * capacity)[:capacity - len(data)]

    short, extra = divmod(capacity, count)
    blocks = []
    for i in range(count):
        size = short + (i >= count - extra)
        blocks.append(data[:size])
        data = data[size:]
    parity = [_parity(block, degree) for block in blocks]
    words = bytes(b for column in zip_longest(*blocks) for b in column if b is not None)
    return version, words + bytes(b for column in zip(*parity) for b in column)


def _bch(value, generator):
    bits = value << (generator.bit_length() - 1)
    remainder = bits
    while remainder.bit_length() >= generator.bit_length():
        remainder ^= generator << (remainder.bit_length() - generator.bit_length())
    return bits | remainder


def _format(grid, mask):
    n = len(grid)
    bits = _bch(mask, 0x537) ^ 0x5412  # Level M contributes 00.
    for i in range(15):
        bit = (bits >> i) & 1
        if i < 8:
            grid[i + (i >= 6)][8] = grid[8][n - 1 - i] = bit
        else:
            grid[8][14 - i + (i == 8)] = grid[n - 15 + i][8] = bit
    grid[n - 8][8] = 1


def _patterns(version):
    n = 17 + 4 * version
    grid = [[None] * n for _ in range(n)]
    for i in range(n):
        grid[6][i] = grid[i][6] = 1 - i % 2

    def square(cx, cy, radius, white):
        for y in range(max(0, cy - radius), min(n, cy + radius + 1)):
            for x in range(max(0, cx - radius), min(n, cx + radius + 1)):
                grid[y][x] = int(max(abs(x - cx), abs(y - cy)) not in white)

    for x, y in ((3, 3), (n - 4, 3), (3, n - 4)):
        square(x, y, 4, (2, 4))
    if version >= 2:
        centers = [6, n - 7] if version < 7 else [6, n // 2, n - 7]
        for x in centers:
            for y in centers:
                if (x, y) not in ((6, 6), (6, n - 7), (n - 7, 6)):
                    square(x, y, 2, (1,))
    if version >= 7:
        bits = _bch(version, 0x1F25)
        for i in range(18):
            x, y = n - 11 + i % 3, i // 3
            grid[y][x] = grid[x][y] = (bits >> i) & 1
    return grid


def _symbol(version, words, mask):
    grid = _patterns(version)
    n = len(grid)
    _format(grid, mask)
    bits = ((byte >> i) & 1 for byte in words for i in range(7, -1, -1))
    # Two columns at a time, skipping the vertical timing pattern.
    rows = range(n - 1, -1, -1)
    for right in range(n - 1, 0, -2):
        if right <= 6:
            right -= 1
        for y in rows:
            for x in (right, right - 1):
                if grid[y][x] is None:
                    grid[y][x] = next(bits, 0) ^ (MASKS[mask](x, y) == 0)
        rows = rows[::-1]
    return grid


def _score(grid):
    n = len(grid)
    dark = sum(map(sum, grid))
    score = 10 * (abs(20 * dark - 10 * n * n) // (n * n))
    for line in [*grid, *zip(*grid)]:
        for _, run in groupby(line):
            length = len(list(run))
            if length >= 5:
                score += length - 2
        # Penalize finder-like ratios preceded or followed by four light modules.
        padded = "0000" + "".join(map(str, line)) + "0000"
        score += 40 * (padded.count("10111010000") + padded.count("00001011101"))
    for above, below in zip(grid, grid[1:]):
        score += 3 * sum(above[x] == above[x + 1] == below[x] == below[x + 1] for x in range(n - 1))
    return score


def matrix(value):
    """Rows of 0 (light) and 1 (dark), excluding the quiet zone."""
    version, words = _codewords(value.encode("utf-8") if isinstance(value, str) else value)
    return min((_symbol(version, words, mask) for mask in range(8)), key=_score)


def svg(value):
    grid = matrix(value)
    n = len(grid) + 8
    path = "".join(f"M{x} {y}h1v1h-1z" for y, row in enumerate(grid, 4)
                   for x, dark in enumerate(row, 4) if dark)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" '
            f'width="{n * 8}" height="{n * 8}" shape-rendering="crispEdges">'
            f'<rect width="100%" height="100%" fill="white"/><path fill="black" d="{path}"/></svg>')


def terminal(value, *, ansi=True):
    """Two rows per character. Without ANSI, use a light background."""
    grid = matrix(value)
    blank = [0] * (len(grid) + 8)
    rows = [blank] * 4 + [[0] * 4 + row + [0] * 4 for row in grid] + [blank] * 5
    lines = []
    for top, bottom in zip(rows[::2], rows[1::2]):
        line = "".join(" ▄▀█"[a * 2 + b] for a, b in zip(top, bottom))
        lines.append("\033[30;47m" + line + "\033[0m" if ansi else line)
    return "\n".join(lines)
