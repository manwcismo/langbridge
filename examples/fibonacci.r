fib <- function(n) {
  if (n < 2) {
    return(n)
  }
  return(fib(n - 1) + fib(n - 2))
}

total <- 0
for (i in 0:9) {
  total <- total + fib(i)
  print(fib(i))
}
cat("total=", total, "\n", sep = "")
