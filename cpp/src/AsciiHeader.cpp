/*
 * Copyright 2026 Square Kilometre Array Observatory
 *
 * Licensed under the BSD 3-Clause License.
 */

#include "ska/pst/bench/AsciiHeader.h"

#include <algorithm>
#include <fstream>
#include <iomanip>

namespace {

  auto trim(const std::string& s) -> std::string
  {
    const auto* ws = " \t\r\n";
    const auto first = s.find_first_not_of(ws);
    if (first == std::string::npos)
    {
      return {};
    }
    return s.substr(first, s.find_last_not_of(ws) - first + 1);
  }

} // namespace

namespace ska::pst::bench {

  AsciiHeader AsciiHeader::from_string(const std::string& text)
  {
    AsciiHeader header;
    std::istringstream lines(text);
    std::string line;
    while (std::getline(lines, line))
    {
      line = trim(line);
      if (line.empty() || line[0] == '#')
      {
        continue;
      }
      // key is the first token, the value is the rest of the line
      const auto split = line.find_first_of(" \t");
      if (split == std::string::npos)
      {
        header.set_val(line, "");
      }
      else
      {
        header.set_val(line.substr(0, split), trim(line.substr(split)));
      }
    }
    return header;
  }

  AsciiHeader AsciiHeader::from_file(const std::string& path)
  {
    std::ifstream file(path);
    if (!file)
    {
      throw std::runtime_error("AsciiHeader: could not open " + path);
    }
    std::stringstream buffer;
    buffer << file.rdbuf();
    return from_string(buffer.str());
  }

  bool AsciiHeader::has(const std::string& key) const
  {
    return std::any_of(entries.begin(), entries.end(), [&](const auto& kv) { return kv.first == key; });
  }

  const std::string& AsciiHeader::get_val(const std::string& key) const
  {
    for (const auto& [k, v] : entries)
    {
      if (k == key)
      {
        return v;
      }
    }
    throw std::out_of_range("AsciiHeader: missing key " + key);
  }

  void AsciiHeader::set_val(const std::string& key, const std::string& value)
  {
    for (auto& kv : entries)
    {
      if (kv.first == key)
      {
        kv.second = value;
        return;
      }
    }
    entries.emplace_back(key, value);
  }

  std::string AsciiHeader::raw() const
  {
    static constexpr int key_width = 22;
    std::ostringstream oss;
    for (const auto& [k, v] : entries)
    {
      oss << std::left << std::setw(key_width) << k << v << '\n';
    }
    return oss.str();
  }

} // namespace ska::pst::bench
