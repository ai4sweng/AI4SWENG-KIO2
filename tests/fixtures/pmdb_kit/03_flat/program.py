scores = {"ali": [80, 90], "veli": [70], "can": []}
report = {}
for name, values in scores.items():
    total = sum(values)
    count = len(values)
    report[name] = total / count
print(report)
