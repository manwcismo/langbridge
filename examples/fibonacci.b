fib(n) {
    if (n < 2) return (n);
    return (fib(n - 1) + fib(n - 2));
}

main() {
    extrn printf;
    auto total, i;
    total = 0;
    i = 0;
    while (i < 10) {
        total = total + fib(i);
        printf("%d*n", fib(i));
        i++;
    }
    printf("total=%d*n", total);
}
