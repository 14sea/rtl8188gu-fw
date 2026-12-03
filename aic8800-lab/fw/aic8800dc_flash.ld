ENTRY(fw_entry)

MEMORY
{
    FLASH (rx) : ORIGIN = 0x08200000, LENGTH = 512K
    /* .data and .bss. End below FW_STATUS (0x0016F000, aic_rom.h); the ROM's sta_info_tab is at 0x00179000.
       The old length (124K) went over both, so a larger .bss would not stop the link. */
    RAM  (rwx) : ORIGIN = 0x00160000, LENGTH = 0xF000
}

SECTIONS
{
    .text :
    {
        KEEP(*(.text.entry))
        *(.text*)
        *(.rodata*)
        . = ALIGN(4);
    } > FLASH

    _sidata = LOADADDR(.data);

    .data :
    {
        . = ALIGN(4);
        _sdata = .;
        *(.data*)
        . = ALIGN(4);
        _edata = .;
    } > RAM AT > FLASH

    .bss (NOLOAD) :
    {
        . = ALIGN(4);
        __bss_start__ = .;
        *(.bss*)
        *(COMMON)
        . = ALIGN(4);
        __bss_end__ = .;
    } > RAM

    _end = .;
}
