#include <functional>
#include <vector>
struct TaskGroup { explicit TaskGroup(int) {} ~TaskGroup() {} void exec(std::function<void()> &&) {} };
void f() {
  TaskGroup group(2);
  std::vector<int> results;
  group.exec([&] { results.push_back(1); });
}
