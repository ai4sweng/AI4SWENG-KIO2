class Account:
    def __init__(self, owner, balance):
        self.owner = owner
        self.balance = balance

    def withdraw(self, amount):
        self.balance -= amount
        assert self.balance >= 0, f"{self.owner} went negative: {self.balance}"

    def deposit(self, amount):
        self.balance += amount


def transfer(src, dst, amount):
    if dst.balance >= amount:
        src.withdraw(amount)
        dst.deposit(amount)


def main():
    a = Account("ayse", 50)
    b = Account("mehmet", 500)
    transfer(b, a, 100)
    transfer(a, b, 200)
    print(a.balance, b.balance)


if __name__ == "__main__":
    main()
