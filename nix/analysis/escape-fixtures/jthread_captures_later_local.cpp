#include <thread>
#include <vector>
void f() {
  std::jthread t;
  std::vector<int> v;
  t = std::jthread([&] { v.push_back(1); });
}
