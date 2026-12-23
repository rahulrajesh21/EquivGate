#pragma once
#include <string>

#include "json.hpp"
#include "store.hpp"

std::string book(Store& store, const Json& move);  // the result, as a line of JSON
