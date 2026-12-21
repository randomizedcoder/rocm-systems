#include <string>
#include <string_view>
int f() { std::string_view v = std::string("abc"); return (int)v.size(); }
