def countdown_sum(n):
    if n == 0:
        return 0
    return n + countdown_sum(n - 2)


def main():
    print(countdown_sum(6))
    print(countdown_sum(5))


if __name__ == "__main__":
    main()
