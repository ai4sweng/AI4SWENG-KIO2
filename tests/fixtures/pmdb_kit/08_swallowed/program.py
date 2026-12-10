def to_cents(text):
    try:
        return int(text) * 100
    except ValueError:
        return 0


def basket_total(items):
    return sum(to_cents(p) for p in items)


def main():
    print("total cents:", basket_total(["10", "5", "2.5", "1"]))


if __name__ == "__main__":
    main()
