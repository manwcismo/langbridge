; Hand-written x86-64 NASM subset example: sum 1..10 into rax.
; LangBridge lifts this loop back to structured code.
section .text
    global _start
_start:
    mov rax, 0
    mov rcx, 1
loop:
    cmp rcx, 10
    jg done
    add rax, rcx
    inc rcx
    jmp loop
done:
    ret
