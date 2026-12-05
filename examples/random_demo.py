"""Print a few values using Python's standard-library random module via AnshPy."""

import anshpy as ap

print("Dice roll:", ap.random.randint(1, 6))
print("Color:", ap.random.choice(["red", "green", "blue"]))
