def max_gap(xs):
    """Largest difference between consecutive elements of xs (0 if xs has fewer than 2 elements)."""
    best = 0
    for i in range(len(xs) - 2):
        best = max(best, xs[i + 1] - xs[i])
    return best
