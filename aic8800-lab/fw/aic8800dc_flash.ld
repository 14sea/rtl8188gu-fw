ENTRY(fw_entry)

MEMORY
{
    FLASH (rx) : ORIGIN = 0x08200000, LENGTH = 512K
    RAM  (rwx) : ORIGIN = 0x00160000, LENGTH = 124K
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
