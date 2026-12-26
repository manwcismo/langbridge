object Fibonacci {
  def fib(n: Int): Int = {
    if (n < 2) {
      return n
    }
    return fib(n - 1) + fib(n - 2)
  }

  def main(args: Array[String]): Unit = {
    var total = 0
    for (i <- 0 until 10) {
      total += fib(i)
      println(fib(i))
    }
    println(s"total=$total")
  }
}
