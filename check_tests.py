with open('apps/documents/tests.py', 'r') as f:
    lines = f.readlines()
    # Show _make_document method (around line 1500-1520 in original, may have shifted)
    for i in range(max(0, 1560), min(len(lines), 1610)):
        print(f'{i+1}: {lines[i]}', end='')