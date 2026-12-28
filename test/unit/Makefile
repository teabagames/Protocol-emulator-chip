# Unit tests: `make` runs all three. One module at a time: make one TOP=fifo MOD=test_fifo
SRC = $(abspath ../../src)
all:
	$(MAKE) one TOP=fullcpu MOD=test_flex
	$(MAKE) one TOP=core MOD=test_storage
	$(MAKE) one TOP=fifo MOD=test_fifo
one:
	$(MAKE) -f sim.mk TOPLEVEL=$(TOP) COCOTB_TEST_MODULES=$(MOD) SIM_BUILD=sim_build_$(TOP) SRC=$(SRC)
	python -m cocotb_tools.check_results results.xml
clean:
	rm -rf sim_build_* results.xml __pycache__
