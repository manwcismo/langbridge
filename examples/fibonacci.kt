fun fib(n: Int): Int {
    if (n < 2) {
        return n
    }
    return fib(n - 1) + fib(n - 2)
}

fun main() {
    var total = 0
    for (i in 0 until 10) {
        total += fib(i)
        println(fib(i))
    }
    println("total=$total")
}
