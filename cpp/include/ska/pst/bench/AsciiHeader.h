/*
 * Copyright 2026 Square Kilometre Array Observatory
 *
 * Licensed under the BSD 3-Clause License.
 */

#ifndef SKA_PST_BENCH_AsciiHeader_h
#define SKA_PST_BENCH_AsciiHeader_h

#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace ska::pst::bench {

  /**
   * @brief A PSRDADA ASCII header: ordered "KEY value" pairs.
   *
   * Lines starting with '#' and blank lines are ignored on parse. Keys keep
   * their original order so that rendered headers diff cleanly against the
   * templates they came from.
   */
  class AsciiHeader
  {
    public:
      //! Parse header text
      static AsciiHeader from_string(const std::string& text);

      //! Read and parse a header file, throws std::runtime_error if unreadable
      static AsciiHeader from_file(const std::string& path);

      //! Return true if the key is present
      bool has(const std::string& key) const;

      //! Return the raw string value of key, throws std::out_of_range if absent
      const std::string& get_val(const std::string& key) const;

      //! Return the value of key converted to T, throws if absent or unparsable
      template <typename T>
      T get(const std::string& key) const
      {
        std::istringstream iss(get_val(key));
        T value{};
        if (!(iss >> value))
        {
          throw std::invalid_argument("AsciiHeader: could not parse " + key + "=" + get_val(key));
        }
        return value;
      }

      //! Set key to value, appending the key if it is not already present
      void set_val(const std::string& key, const std::string& value);

      //! Set key to a numeric value, formatted without loss of precision
      template <typename T>
      void set(const std::string& key, T value)
      {
        std::ostringstream oss;
        oss.precision(15);
        oss << value;
        set_val(key, oss.str());
      }

      //! Render as "KEY<padding>value" lines
      std::string raw() const;

    private:
      std::vector<std::pair<std::string, std::string>> entries;
  };

} // namespace ska::pst::bench

#endif // SKA_PST_BENCH_AsciiHeader_h
