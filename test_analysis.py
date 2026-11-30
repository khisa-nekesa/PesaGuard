from analysis import combined_score, validate_threshold, clamp_threshold

# combined score = the strongest signal
assert combined_score(1.0, 0.1, 0.0) == 1.0
assert combined_score(0.2, 0.5, 0.3) == 0.5
assert combined_score(0.0, 0.0, 0.0) == 0.0

# allowed threshold band 0.70 to 0.95
assert validate_threshold(0.90) == 0.90
assert validate_threshold("0.85") == 0.85
assert validate_threshold(0.70) == 0.70
assert validate_threshold(0.95) == 0.95
for bad in (0.69, 0.96, 1.0, 1.01, 5, -1, "abc", None):
    try:
        validate_threshold(bad)
        raise AssertionError(f"{bad!r} should have been rejected")
    except ValueError:
        pass

# safety net if the database value is changed directly
assert clamp_threshold(1.5) == 0.95
assert clamp_threshold(0.1) == 0.70
assert clamp_threshold(0.9) == 0.9

print("All tests passed")