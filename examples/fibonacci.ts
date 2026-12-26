function fib(n: number): number {
    if (n < 2) {
        return n;
    }
    return fib(n - 1) + fib(n - 2);
}

let total: number = 0;
for (let i = 0; i < 10; i++) {
    total += fib(i);
    console.log(fib(i));
}
console.log("total=" + total);
