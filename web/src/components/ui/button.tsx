import type { ComponentProps } from 'react'
import { Slot } from '@radix-ui/react-slot'
import { cva, type VariantProps } from 'class-variance-authority'
import { cn } from '@/lib/utils'

const buttonVariants = cva(
  'inline-flex shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-xl text-sm font-medium transition-colors disabled:pointer-events-none disabled:opacity-50 [&_svg]:shrink-0 [&_svg:not([class*=size-])]:size-[17px]',
  {
    variants: {
      variant: {
        default: 'bg-primary text-white hover:bg-[#174533]',
        outline: 'border bg-white hover:bg-muted',
        secondary: 'bg-secondary text-primary hover:bg-[#deecdf]',
        ghost: 'hover:bg-muted text-muted-foreground hover:text-foreground',
        destructive: 'bg-[#b6483a] text-white hover:bg-[#9c382c]',
      },
      size: { default: 'h-11 px-5', sm: 'h-9 px-3 rounded-lg text-[13px]', icon: 'size-10' },
    },
    defaultVariants: { variant: 'default', size: 'default' },
  },
)

export function Button({className, variant, size, asChild, ...props}: ComponentProps<'button'> &
  VariantProps<typeof buttonVariants> & {asChild?: boolean}) {
  const Comp = asChild ? Slot : 'button'
  return <Comp data-slot="button" className={cn(buttonVariants({variant, size}), className)} {...props} />
}
