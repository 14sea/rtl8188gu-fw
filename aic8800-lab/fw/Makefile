CC      = arm-none-eabi-gcc
OBJCOPY = arm-none-eabi-objcopy
OBJDUMP = arm-none-eabi-objdump
SIZE    = arm-none-eabi-size

LWIP_DIR = ../lwip/src
LDSCRIPT = aic8800dc_flash.ld

CFLAGS  = -mcpu=cortex-m4 -mthumb -mfloat-abi=soft -Os -ffreestanding -nostdlib \
          -ffunction-sections -fdata-sections \
          -Wall -Wextra -Werror=implicit-function-declaration \
          -Iinclude -I$(LWIP_DIR)/include
LDFLAGS = -T $(LDSCRIPT) -nostdlib -Wl,--gc-sections -lgcc

LWIP_SRCS = \
	$(LWIP_DIR)/core/def.c \
	$(LWIP_DIR)/core/inet_chksum.c \
	$(LWIP_DIR)/core/init.c \
	$(LWIP_DIR)/core/ip.c \
	$(LWIP_DIR)/core/mem.c \
	$(LWIP_DIR)/core/memp.c \
	$(LWIP_DIR)/core/netif.c \
	$(LWIP_DIR)/core/pbuf.c \
	$(LWIP_DIR)/core/tcp.c \
	$(LWIP_DIR)/core/tcp_in.c \
	$(LWIP_DIR)/core/tcp_out.c \
	$(LWIP_DIR)/core/timeouts.c \
	$(LWIP_DIR)/core/udp.c \
	$(LWIP_DIR)/core/ipv4/etharp.c \
	$(LWIP_DIR)/core/ipv4/icmp.c \
	$(LWIP_DIR)/core/ipv4/ip4.c \
	$(LWIP_DIR)/core/ipv4/ip4_addr.c \
	$(LWIP_DIR)/netif/ethernet.c

GAME_HTML = ../../firmware/src/game.html
MK_PAGE   = ../../host/ota2/mk_game_page.py

SRCS = src/main.c src/libc_shim.c src/netif_aic.c src/portal.c src/game_page.c $(LWIP_SRCS)
OBJS = $(SRCS:.c=.o)

all: build/aic_fw_xip.bin

$(LWIP_DIR)/core/tcp.c:
	@echo "lwIP is not in ../lwip: run sh get_lwip.sh first" && false

$(OBJS): $(LWIP_DIR)/core/tcp.c

# lwipopts.h and aic_rom.h change how lwIP and the firmware compile: rebuild all objects when a header changes
HDRS = $(wildcard include/*.h include/arch/*.h)
$(OBJS): $(HDRS)

# the same page as the RTL8188GU access point (one source: firmware/src/game.html)
src/game_page.c: $(GAME_HTML) $(MK_PAGE)
	python3 $(MK_PAGE) $(GAME_HTML) $@

build/aic_fw_xip.elf: $(OBJS) $(LDSCRIPT)
	@mkdir -p build
	$(CC) $(CFLAGS) $(OBJS) $(LDFLAGS) -o $@
	$(SIZE) $@

build/aic_fw_xip.bin: build/aic_fw_xip.elf
	$(OBJCOPY) -O binary $< $@

# portal.c with the real lwIP on the computer (test/portal_test.c); HOSTCC is the computer's compiler
HOSTCC ?= cc
test: build/portal_test
	./build/portal_test

build/portal_test: test/portal_test.c src/portal.c src/game_page.c $(LWIP_SRCS) include/aic_rom.h include/lwipopts.h \
		test/include/lwipopts.h test/include/arch/cc.h test/include/test_status.h
	@mkdir -p build
	$(HOSTCC) -O1 -g -Wall -Wextra -fsanitize=address,undefined -Itest/include -Iinclude -I$(LWIP_DIR)/include \
		-include test/include/test_status.h -o $@ test/portal_test.c src/portal.c src/game_page.c $(LWIP_SRCS)

.PHONY: all clean test

clean:
	rm -f $(OBJS) src/game_page.c
	rm -rf build
