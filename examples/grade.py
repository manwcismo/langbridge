# Grade report demo
def grade(score):
    if score >= 90:
        return "A"
    elif score >= 60:
        return "B"
    else:
        return "C"


total = 0
for i in range(1, 11):
    total += i

print(total)
print(grade(85))
print("even" if total % 2 == 0 else "odd")
