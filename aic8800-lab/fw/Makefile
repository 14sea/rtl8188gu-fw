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

SRCS = src/main.c src/libc_shim.c src/netif_aic.c $(LWIP_SRCS)
OBJS = $(SRCS:.c=.o)

all: build/aic_fw_xip.bin

build/aic_fw_xip.elf: $(OBJS) $(LDSCRIPT)
	@mkdir -p build
	$(CC) $(CFLAGS) $(OBJS) $(LDFLAGS) -o $@
	$(SIZE) $@

build/aic_fw_xip.bin: build/aic_fw_xip.elf
	$(OBJCOPY) -O binary $< $@

clean:
	rm -f $(OBJS)
	rm -rf build
