def parse_price(text):
    return float(text.replace(",", "."))


def total(prices):
    return sum(parse_price(p) for p in prices)


def main():
    prices = ["12,50", "7,25", "3.000,00"]
    print("total:", total(prices))


main()  # added so that both tools have something to record
