function fib(n)
    if n < 2
        return n
    end
    return fib(n - 1) + fib(n - 2)
end

total = 0
for i in 0:9
    total += fib(i)
    println(fib(i))
end
println("total=$total")
