def load_customers():
    return {"ayse": "gold", "mehmet": "silver", "zeynep": "bronze"}


DISCOUNTS = {"gold": 0.20, "silver": 0.10}


def discount_rate(tier):
    return DISCOUNTS.get(tier)


def line_total(price, qty):
    return price * qty


def order_total(customer, items):
    tier = load_customers()[customer]
    rate = discount_rate(tier)
    subtotal = 0
    for price, qty in items:
        subtotal += line_total(price, qty)
    return subtotal * (1 - rate)


def main():
    orders = [
        ("ayse", [(100, 2)]),
        ("mehmet", [(50, 1), (20, 3)]),
        ("zeynep", [(30, 4)]),
    ]
    for customer, items in orders:
        print(customer, order_total(customer, items))


if __name__ == "__main__":
    main()
