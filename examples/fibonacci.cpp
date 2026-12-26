#include <iostream>

int fib(int n) {
    if (n < 2) {
        return n;
    }
    return fib(n - 1) + fib(n - 2);
}

int main() {
    int total = 0;
    for (int i = 0; i < 10; i++) {
        total += fib(i);
        std::cout << fib(i) << std::endl;
    }
    std::cout << "total=" << total << std::endl;
    return 0;
}
