use strict;
use warnings;

sub fib {
    my ($n) = @_;
    if ($n < 2) {
        return $n;
    }
    return fib($n - 1) + fib($n - 2);
}

my $total = 0;
for (my $i = 0; $i < 10; $i++) {
    $total += fib($i);
    print fib($i) . "\n";
}
print "total=" . $total . "\n";
