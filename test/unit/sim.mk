SIM = icarus
TOPLEVEL_LANG = verilog
VERILOG_SOURCES = $(SRC)/fullcpu.v $(SRC)/storage.v
include $(shell cocotb-config --makefiles)/Makefile.sim
