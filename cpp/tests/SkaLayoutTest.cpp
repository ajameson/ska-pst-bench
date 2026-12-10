/*
 * Copyright 2026 Square Kilometre Array Observatory
 *
 * Licensed under the BSD 3-Clause License.
 *
 * Expected values come from dspsr's Kernel/Formats/ska1/tests/data headers,
 * which are the reference for what SKAParallelUnpacker reads.
 */

#include "ska/pst/bench/SkaLayout.h"

#include <gtest/gtest.h>

using ska::pst::bench::AsciiHeader;
using ska::pst::bench::SkaLayout;

namespace {

  const char* low_header = "HDR_SIZE 16384\nNCHAN 192\nNPOL 2\nNDIM 2\nNBIT 16\nTSAMP 207.36\n"
                           "UDP_NSAMP 32\nUDP_NCHAN 24\nWT_NSAMP 32\nWT_VALID 1\nINSTRUMENT LowCBF\n";

  const char* mid_header = "HDR_SIZE 16384\nNCHAN 555\nNPOL 2\nNDIM 2\nNBIT 8\nTSAMP 16.276041667\n"
                           "UDP_NSAMP 4\nUDP_NCHAN 185\nWT_NSAMP 4\nWT_VALID 1\nINSTRUMENT MidCBF\n";

} // namespace

TEST(SkaLayoutTest, low_matches_dspsr_reference_headers) // NOLINT
{
  const auto h = AsciiHeader::from_string(low_header);
  const SkaLayout layout(h);
  EXPECT_EQ(layout.packets_per_heap(), 8U);
  EXPECT_EQ(layout.data_heap_bytes(), 49152U); // RESOLUTION in low_data_header.txt

  const auto w = layout.make_weights_header(h);
  EXPECT_EQ(w.get<unsigned>("RESOLUTION"), 416U);
  EXPECT_EQ(w.get<unsigned>("BLOCK_HEADER_BYTES"), 32U);
  EXPECT_EQ(w.get<unsigned>("BLOCK_DATA_BYTES"), 384U);
  EXPECT_EQ(w.get<unsigned>("PACKET_WEIGHTS_SIZE"), 48U);
  EXPECT_EQ(w.get<unsigned>("NBIT"), 16U);
  EXPECT_EQ(w.get<unsigned>("NPOL"), 1U);
  EXPECT_DOUBLE_EQ(w.get<double>("TSAMP"), 6635.52);
  EXPECT_NEAR(w.get<double>("BYTES_PER_SECOND"), 57870.3703703704, 1e-6);
  EXPECT_EQ(w.get_val("INSTRUMENT"), "LowCBF"); // metadata carried over
}

TEST(SkaLayoutTest, mid_8bit_weights_layout) // NOLINT
{
  const auto h = AsciiHeader::from_string(mid_header);
  const SkaLayout layout(h);
  EXPECT_EQ(layout.packets_per_heap(), 3U);
  EXPECT_EQ(layout.data_heap_bytes(), 555U * 2 * 2 * 4); // 8-bit: one byte per value
  EXPECT_EQ(layout.weights_heap_bytes(), 1122U); // RESOLUTION in mid_8b_weights_header.txt
  EXPECT_EQ(layout.make_weights_header(h).get<unsigned>("BLOCK_DATA_BYTES"), 1110U);
}

TEST(SkaLayoutTest, data_header_rate_is_consistent) // NOLINT
{
  const auto h = AsciiHeader::from_string(low_header);
  const SkaLayout layout(h);
  const auto d = layout.make_data_header(h);
  // 192 channels * 2 pol * 2 dim * 2 bytes every 207.36 us
  EXPECT_NEAR(d.get<double>("BYTES_PER_SECOND"), 192.0 * 8 / 207.36e-6, 1e-3);
}

TEST(SkaLayoutTest, heaps_per_block_rounds_up) // NOLINT
{
  const SkaLayout layout(AsciiHeader::from_string(low_header));
  EXPECT_EQ(layout.heaps_per_block(49152), 1U);
  EXPECT_EQ(layout.heaps_per_block(49153), 2U);
  EXPECT_EQ(layout.heaps_per_block(0), 1U);
}

TEST(SkaLayoutTest, rejects_inconsistent_headers) // NOLINT
{
  auto h = AsciiHeader::from_string(low_header);
  h.set("NCHAN", 200); // not a multiple of UDP_NCHAN=24
  EXPECT_THROW(SkaLayout{h}, std::invalid_argument);

  h = AsciiHeader::from_string(low_header);
  h.set("NBIT", 4);
  EXPECT_THROW(SkaLayout{h}, std::invalid_argument);

  h = AsciiHeader::from_string(low_header);
  h.set("WT_NSAMP", 5); // UDP_NSAMP=32 not a multiple
  EXPECT_THROW(SkaLayout{h}, std::invalid_argument);
}
