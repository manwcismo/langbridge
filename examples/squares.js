// Sum of squares demo
const square = (n) => n * n;

let values = [1, 2, 3, 4];
let sum = 0;
for (const v of values) {
  sum += square(v);
}

console.log(`sum=${sum}`);
console.log(sum > 20 ? "big" : "small");
