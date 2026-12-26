int fib(int n) {
  if (n < 2) {
    return n;
  }
  return fib(n - 1) + fib(n - 2);
}

void main() {
  int total = 0;
  for (int i = 0; i < 10; i++) {
    total += fib(i);
    print(fib(i));
  }
  print("total=$total");
}
