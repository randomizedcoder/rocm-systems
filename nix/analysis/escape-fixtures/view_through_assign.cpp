#include <string>
#include <string_view>
std::string_view f() { std::string s = "x"; std::string_view v = s; return v; }
