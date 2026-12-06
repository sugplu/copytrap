"""Pure-Python QR Code SVG generator (ISO/IEC 18004, Byte mode, ECC Level L).

Zero external dependencies; supports Versions 1-10 (up to 271 UTF-8 bytes),
which comfortably covers local classroom and LTI join URLs.
"""

_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_EXP[_i + 255] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
del _i, _x

# (version, total_codewords, ec_per_block, g1_blocks, g1_data, g2_blocks, g2_data, align_coords)
_VERSIONS = [
    (1, 26, 7, 1, 19, 0, 0, []),
    (2, 44, 10, 1, 34, 0, 0, [6, 18]),
    (3, 70, 15, 1, 55, 0, 0, [6, 22]),
    (4, 100, 20, 1, 80, 0, 0, [6, 26]),
    (5, 134, 26, 1, 108, 0, 0, [6, 30]),
    (6, 172, 18, 2, 68, 0, 0, [6, 34]),
    (7, 196, 20, 2, 78, 0, 0, [6, 22, 38]),
    (8, 242, 24, 2, 97, 0, 0, [6, 24, 42]),
    (9, 292, 30, 2, 116, 0, 0, [6, 26, 46]),
    (10, 346, 18, 2, 68, 2, 69, [6, 28, 50]),
]

_MASK_FUNCS = [
    lambda r, c: (r + c) % 2 == 0,
    lambda r, c: r % 2 == 0,
    lambda r, c: c % 3 == 0,
    lambda r, c: (r + c) % 3 == 0,
    lambda r, c: (r // 2 + c // 3) % 2 == 0,
    lambda r, c: (r * c) % 2 + (r * c) % 3 == 0,
    lambda r, c: ((r * c) % 2 + (r * c) % 3) % 2 == 0,
    lambda r, c: ((r + c) % 2 + (r * c) % 3) % 2 == 0,
]


def _gf_mul(a, b):
    return 0 if a == 0 or b == 0 else _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_gen_poly(degree):
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        factor = _GF_EXP[i]
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, factor)
        poly = nxt
    return poly


def _rs_encode(data, ec_len):
    gen = _rs_gen_poly(ec_len)
    buf = list(data) + [0] * ec_len
    for i in range(len(data)):
        coef = buf[i]
        if coef != 0:
            for j in range(1, len(gen)):
                buf[i + j] ^= _gf_mul(gen[j], coef)
    return buf[len(data):]


def _bch(val, poly, width, data_bits):
    d = val << (width - data_bits)
    rem = d
    for bit in range(width - 1, width - data_bits - 1, -1):
        if rem & (1 << bit):
            rem ^= poly << (bit - (width - data_bits))
    return d | rem


def _format_bits(mask_id):
    # ECC Level L = 0b01; generator 0x537; XOR mask 0x5412
    raw = _bch((0b01 << 3) | mask_id, 0x537, 15, 5) ^ 0x5412
    return [(raw >> i) & 1 for i in range(14, -1, -1)]


def _version_bits(version):
    # Generator 0x1F25, 18 bits total, 6 data bits
    raw = _bch(version, 0x1F25, 18, 6)
    return [(raw >> i) & 1 for i in range(17, -1, -1)]


def _build_base(version, align_coords):
    size = 17 + 4 * version
    grid = [[None] * size for _ in range(size)]
    func = [[False] * size for _ in range(size)]

    def put(r, c, val):
        grid[r][c] = 1 if val else 0
        func[r][c] = True

    def finder(r0, c0):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_core = 2 <= dr <= 4 and 2 <= dc <= 4
                    put(r, c, in_outer and (on_border or in_core))

    finder(0, 0)
    finder(0, size - 7)
    finder(size - 7, 0)

    for r in align_coords:
        for c in align_coords:
            if (r < 9 and c < 9) or (r < 9 and c > size - 10) or (r > size - 10 and c < 9):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    put(r + dr, c + dc, abs(dr) == 2 or abs(dc) == 2 or (dr == 0 and dc == 0))

    for i in range(8, size - 8):
        if not func[6][i]:
            put(6, i, i % 2 == 0)
        if not func[i][6]:
            put(i, 6, i % 2 == 0)

    put(4 * version + 9, 8, 1)

    # Reserve format areas
    for i in range(9):
        if i != 6:
            func[8][i] = True
            func[i][8] = True
    for i in range(8):
        func[8][size - 1 - i] = True
    for i in range(7):
        func[size - 1 - i][8] = True

    if version >= 7:
        vbits = _version_bits(version)
        for i in range(18):
            bit = vbits[17 - i]
            a, b = i // 3, size - 11 + (i % 3)
            put(a, b, bit)
            put(b, a, bit)

    return size, grid, func


def _apply_format(grid, size, mask_id):
    bits = _format_bits(mask_id)
    # Top-left around finder
    coords_a = [(8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
                (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8)]
    for (r, c), b in zip(coords_a, bits):
        grid[r][c] = b
    # Split across bottom-left and top-right
    for i in range(7):
        grid[size - 1 - i][8] = bits[i]
    for i in range(8):
        grid[8][size - 8 + i] = bits[7 + i]


def _penalty(grid, size):
    score = 0
    # 1. Five or more same-color modules in a row/column
    for line_fn in (lambda r, c: grid[r][c], lambda r, c: grid[c][r]):
        for a in range(size):
            run_val, run_len = None, 0
            for b in range(size):
                v = line_fn(a, b)
                if v == run_val:
                    run_len += 1
                else:
                    if run_len >= 5:
                        score += 3 + (run_len - 5)
                    run_val, run_len = v, 1
            if run_len >= 5:
                score += 3 + (run_len - 5)
    # 2. 2x2 blocks
    for r in range(size - 1):
        for c in range(size - 1):
            v = grid[r][c]
            if v == grid[r][c + 1] == grid[r + 1][c] == grid[r + 1][c + 1]:
                score += 3
    # 3. Finder-like patterns 1:1:3:1:1 with 4 light modules on either side
    pat1 = [1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0]
    pat2 = [0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1]
    for r in range(size):
        row = grid[r]
        col = [grid[k][r] for k in range(size)]
        for c in range(size - 10):
            if row[c:c + 11] == pat1 or row[c:c + 11] == pat2:
                score += 40
            if col[c:c + 11] == pat1 or col[c:c + 11] == pat2:
                score += 40
    # 4. Dark ratio balance
    dark = sum(sum(row) for row in grid)
    pct = (dark * 100) // (size * size)
    score += min(abs(pct - (pct // 5) * 5 - 50) // 5, abs((pct // 5) * 5 - 50) // 5) * 10
    return score


def encode_matrix(text):
    """Return a 2D list of 0/1 modules representing the QR code for `text`."""
    raw = text.encode("utf-8")
    spec = None
    for row in _VERSIONS:
        ver, _, _, g1b, g1d, g2b, g2d, _ = row
        cap = g1b * g1d + g2b * g2d
        count_bits = 8 if ver <= 9 else 16
        needed_bits = 4 + count_bits + len(raw) * 8
        if (needed_bits + 7) // 8 <= cap:
            spec = row
            break
    if spec is None:
        raise ValueError("Text too long for QR code")

    ver, total_cw, ec_len, g1b, g1d, g2b, g2d, align = spec
    data_cap = g1b * g1d + g2b * g2d
    count_bits = 8 if ver <= 9 else 16

    bits = []
    def push(val, n):
        for i in range(n - 1, -1, -1):
            bits.append((val >> i) & 1)

    push(0b0100, 4)  # Byte mode
    push(len(raw), count_bits)
    for b in raw:
        push(b, 8)
    for _ in range(min(4, data_cap * 8 - len(bits))):
        bits.append(0)
    while len(bits) % 8:
        bits.append(0)

    data_cw = [0] * (len(bits) // 8)
    for idx in range(len(data_cw)):
        val = 0
        for b in bits[idx * 8:(idx + 1) * 8]:
            val = (val << 1) | b
        data_cw[idx] = val
    pad = (0xEC, 0x11)
    p = 0
    while len(data_cw) < data_cap:
        data_cw.append(pad[p])
        p ^= 1

    blocks, ec_blocks = [], []
    pos = 0
    for count, length in ((g1b, g1d), (g2b, g2d)):
        for _ in range(count):
            blk = data_cw[pos:pos + length]
            pos += length
            blocks.append(blk)
            ec_blocks.append(_rs_encode(blk, ec_len))

    codewords = []
    max_d = max(len(b) for b in blocks)
    for i in range(max_d):
        for b in blocks:
            if i < len(b):
                codewords.append(b[i])
    for i in range(ec_len):
        for e in ec_blocks:
            codewords.append(e[i])

    stream = []
    for cw in codewords:
        for i in range(7, -1, -1):
            stream.append((cw >> i) & 1)

    size, base_grid, func = _build_base(ver, align)
    coords = []
    col = size - 1
    up = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if up else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not func[r][c]:
                    coords.append((r, c))
        up = not up
        col -= 2

    best_grid = None
    best_score = None
    for mask_id, mask_fn in enumerate(_MASK_FUNCS):
        g = [row[:] for row in base_grid]
        for idx, (r, c) in enumerate(coords):
            bit = stream[idx] if idx < len(stream) else 0
            g[r][c] = bit ^ (1 if mask_fn(r, c) else 0)
        _apply_format(g, size, mask_id)
        sc = _penalty(g, size)
        if best_score is None or sc < best_score:
            best_score = sc
            best_grid = g
    return best_grid


def to_svg(text, module_px=6, quiet=4, fg="#0f172a", bg="#ffffff"):
    """Return a crisp, scannable SVG string for `text`."""
    matrix = encode_matrix(text)
    n = len(matrix)
    total = (n + 2 * quiet) * module_px
    paths = []
    for r, row in enumerate(matrix):
        for c, v in enumerate(row):
            if v:
                x = (c + quiet) * module_px
                y = (r + quiet) * module_px
                paths.append(f"M{x},{y}h{module_px}v{module_px}h-{module_px}z")
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'width="{total}" height="{total}" shape-rendering="crispEdges" role="img" '
        f'aria-label="QR code">'
        f'<rect width="100%" height="100%" fill="{bg}"/>'
        f'<path d="{"".join(paths)}" fill="{fg}"/></svg>'
    )
