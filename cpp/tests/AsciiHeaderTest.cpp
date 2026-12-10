/*
 * Copyright 2026 Square Kilometre Array Observatory
 *
 * Licensed under the BSD 3-Clause License.
 */

#include "ska/pst/bench/AsciiHeader.h"

#include <gtest/gtest.h>

using ska::pst::bench::AsciiHeader;

TEST(AsciiHeaderTest, parses_values_comments_and_blank_lines) // NOLINT
{
  auto h = AsciiHeader::from_string("# comment\nNCHAN   192\n\nSOURCE  J0437-4715 extra\nTSAMP 207.36\n");
  EXPECT_EQ(h.get<unsigned>("NCHAN"), 192U);
  EXPECT_EQ(h.get_val("SOURCE"), "J0437-4715 extra");
  EXPECT_DOUBLE_EQ(h.get<double>("TSAMP"), 207.36);
  EXPECT_FALSE(h.has("comment"));
}

TEST(AsciiHeaderTest, missing_or_bad_values_throw) // NOLINT
{
  auto h = AsciiHeader::from_string("NCHAN abc\n");
  EXPECT_THROW(h.get<unsigned>("NCHAN"), std::invalid_argument);
  EXPECT_THROW(h.get_val("NBIT"), std::out_of_range);
}

TEST(AsciiHeaderTest, set_replaces_in_place_and_appends) // NOLINT
{
  auto h = AsciiHeader::from_string("A 1\nB 2\n");
  h.set("A", 3);
  h.set("C", 6635.52);
  EXPECT_EQ(AsciiHeader::from_string(h.raw()).get_val("A"), "3");
  EXPECT_EQ(h.raw().find("A"), 0U); // order preserved
  EXPECT_EQ(h.get_val("C"), "6635.52");
}
