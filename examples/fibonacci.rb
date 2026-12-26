def fib(n)
  if n < 2
    return n
  end
  return fib(n - 1) + fib(n - 2)
end

total = 0
for i in 0...10
  total += fib(i)
  puts fib(i)
end
puts "total=#{total}"
