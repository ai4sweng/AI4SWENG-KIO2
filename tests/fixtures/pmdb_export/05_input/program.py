def read_numbers():
    n = int(input())
    parts = input().split()
    return [int(p) for p in parts[:n]]


def average(nums):
    return sum(nums) / len(nums)


def main():
    nums = read_numbers()
    print("average:", average(nums))


if __name__ == "__main__":
    main()
