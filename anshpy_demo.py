"""A small AnshPy example. Access modules through the ``up`` namespace."""

import anshpy as up


def main() -> None:
    print(f"Your dice roll: {up.random.randint(1, 6)}")


if __name__ == "__main__":
    main()
