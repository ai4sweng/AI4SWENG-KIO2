VAT = 0.20


def add_vat(amount):
    return amount * (1 + VAT)


def line_amount(price, qty):
    return add_vat(price * qty)


def invoice_total(lines):
    total = 0
    for price, qty in lines:
        total += line_amount(price, qty)
    return add_vat(total)


def main():
    lines = [(100, 2), (50, 1)]
    total = invoice_total(lines)
    print("Invoice total:", round(total, 2))


if __name__ == "__main__":
    main()
