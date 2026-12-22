import io

src = io.open("apps/documents/services.py", encoding="utf-8").read().splitlines(True)
idxs = [i for i, l in enumerate(src) if l.startswith("def release_revision(")]
print("defs at lines", [i + 1 for i in idxs])
blocks = []
for i in idxs:
    s = i - 5
    e = i + 1
    while e < len(src) and not (src[e].startswith("def ") or src[e].startswith("# ---")):
        e += 1
    blocks.append(src[s:e])
for n, b in enumerate(blocks):
    print(n, len(b), b[0].rstrip(), "->", b[-1].rstrip())
print("all equal:", all(b == blocks[0] for b in blocks))
