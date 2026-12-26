func fib(_ n: Int) -> Int {
    if n < 2 {
        return n
    }
    return fib(n - 1) + fib(n - 2)
}

var total = 0
for i in 0..<10 {
    total += fib(i)
    print(fib(i))
}
print("total=\(total)")
