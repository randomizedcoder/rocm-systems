#include <thread>
#include <vector>
void f() {
  std::vector<int> v;
  std::jthread t([&] { v.push_back(1); });
}
